"""The live engine behind the dashboard.

Folds a feed into race state and, as the race moves on, recomputes a pit
recommendation for the car being advised - and then, once that call is out, for
every other car still running.

The one structural constraint: **the simulation must not run on the event
loop.** A twelve-option decision is a second or two of solid numpy, and doing
that inline would stall ingest and stop the screen updating exactly when a
strategy call is being made. It runs in a worker thread, and the last completed
answer stays on screen while the next one is computed.

Which feed is underneath is irrelevant here - `SignalRFeed` during a race,
`ReplayFeed` at 60x for a demo. That is the point of the `RaceFeed` abstraction,
and it is why this can be shown working without waiting a fortnight for a race.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np

from pitwall.feed.base import RaceFeed
from pitwall.feed.signalr import SignalRFeed
from pitwall.laps import CleanLapConfig, LapCollector, TrackRegime, filter_laps
from pitwall.latency import LatencyLog, LatencySample
from pitwall.ledger import Forecast, ForecastLog, PredictionLog, prediction_from
from pitwall.models import (
    MAX_TREND_ERROR,
    AttritionModel,
    DegradationPrior,
    HazardModel,
    NeutralisationModel,
    OvertakingModel,
    PaceFit,
    PitLossModel,
    RivalStopModel,
    code_version,
    fit_pace,
    model_fingerprint,
    normalise_circuit,
    unfitted_models,
)
from pitwall.sim import (
    PACE_ERROR_SD,
    SimConfig,
    entries_from_state,
    evaluate_actions,
    simulate,
    tuned,
    undercut_threats,
)
from pitwall.sim.decision import DECISIVE_MARGIN
from pitwall.state.models import RaceState

log = logging.getLogger(__name__)


def _is_gap(value: object) -> bool:
    """Whether a timing field actually holds a gap rather than a lap marker."""
    text = str(value or "").strip()
    return bool(text) and not text.upper().startswith("LAP")


def _laps_in(ledger: PredictionLog | ForecastLog | None) -> set[int]:
    """Laps a ledger file already holds a row for, so a relaunch does not repeat them.

    For the call log only the focus car's rows count: a lap whose field calls
    were written but whose focus call was not still needs its focus call.
    """
    if ledger is None:
        return set()
    laps: set[int] = set()
    for row in ledger.entries():
        if row.get("focus", True) is False:
            continue
        try:
            laps.add(int(row["lap"]))
        except (KeyError, TypeError, ValueError):
            continue
    return laps


def _field_calls_in(ledger: PredictionLog | None) -> set[tuple[int, str]]:
    """(lap, car) pairs already written as field calls, for the same reason."""
    if ledger is None:
        return set()
    calls: set[tuple[int, str]] = set()
    for row in ledger.entries():
        if row.get("focus", True) is not False:
            continue
        try:
            calls.add((int(row["lap"]), str(row["driver"])))
        except (KeyError, TypeError, ValueError):
            continue
    return calls


# Recompute at most this often. A decision costs a second or two of CPU, and the
# answer does not move meaningfully between consecutive laps.
MIN_SECONDS_BETWEEN_ADVICE = 8.0

# Below this the finishing distribution is too noisy to publish a margin from -
# the difference between two options would be sampling error. If the budget
# cannot be met at this many simulations, the honest response is to say so rather
# than to keep degrading quietly.
MIN_SIMS = 300
# Aim here rather than at the budget itself. Controlling on the last decision
# while being judged on p99 means leaving headroom for the slow ones.
BUDGET_TARGET = 0.65
# Move this fraction of the way to the new estimate each time. Undamped, one slow
# decision halves the simulation count and the next doubles it back.
ADAPT_DAMPING = 0.5
# The first decision is the one the controller cannot correct, because it has no
# measurement yet - and with fifty decisions in a race, one uncorrected outlier
# *is* the p99. So start below the ceiling and let the loop earn its way up,
# rather than spending the budget on the one lap that has no evidence behind it.
WARMUP_SIMS = 600
# The rest of the field is advised after the focus call, and gives way to the
# next lap: it stops when a new lap starts or when this many seconds have gone,
# whichever is first. A lap is 70-100 s and a car's call about one second, so a
# full field normally fits with time to spare. What is cut short is said so.
FIELD_SECONDS = 40.0


@dataclass
class Advice:
    lap: int
    driver: str
    tla: str
    call: str
    decisive: bool
    expected_position: float
    margin: float
    options: list[dict[str, Any]] = field(default_factory=list)
    threats: list[dict[str, Any]] = field(default_factory=list)
    distribution: dict[int, float] = field(default_factory=dict)
    computed_at: float = 0.0
    refused: str = ""
    extrapolated: bool = False


class Engine:
    """Folds a feed and keeps a current recommendation."""

    def __init__(
        self,
        feed: RaceFeed,
        *,
        hazard: HazardModel | None = None,
        attrition: AttritionModel | None = None,
        pit_loss: PitLossModel | None = None,
        degradation: DegradationPrior | None = None,
        overtaking: OvertakingModel | None = None,
        neutralisation: NeutralisationModel | None = None,
        driver: str = "",
        sims: int = 1500,
        log: PredictionLog | None = None,
        forecasts: ForecastLog | None = None,
        latency: LatencyLog | None = None,
        horizon: int = 10,
        rehearsal: bool = False,
        field_calls: bool = True,
        dirty_air: bool = True,
        pace_error: float | None = PACE_ERROR_SD,
        rivals: RivalStopModel | None = None,
    ) -> None:
        self.feed = feed
        # When every other car stops, measured. None is the simulation as it was
        # until December 2026: only the car being advised ever stopped.
        self.rivals = rivals
        # Keep laps run in another car's wake and fit what the wake costs,
        # rather than filtering every lap within 2 s of the car ahead. Off is the
        # engine as it ran until December 2026.
        self.dirty_air = dirty_air
        # How far each car's fitted pace may be wrong, drawn per simulated race.
        # None is the simulation as it was until December 2026.
        self.pace_error = pace_error
        self.hazard = hazard
        self.attrition = attrition
        self.pit_loss = pit_loss
        self.degradation = degradation
        self.overtaking = overtaking
        self.neutralisation = neutralisation
        self.requested_driver = driver.upper()
        # The ceiling. The controller ramps toward it and never past it.
        self.max_sims = sims
        self.sims = min(sims, WARMUP_SIMS)
        self.sims_floor_hit = False
        self.log = log
        self.forecasts = forecasts
        self.latency = latency
        self.horizon = horizon
        # A rehearsal writes to the ledger from a session that is not a race, so
        # the two race-only guards below are relaxed. It is the only way to
        # exercise the write path against a live feed: practice never sends
        # `LapCount`, so a dashboard left running through FP2 otherwise proves
        # the feed and the reducer and nothing at all about the ledger - which is
        # the part that has never run live. The CLI forces `commit=False` and a
        # `source` of "rehearsal of ..." alongside it, so relaxing the guard
        # cannot put a practice call anywhere the real ledger is read from.
        self.rehearsal = rehearsal
        # Advise every running car, not just the one on screen. Off reproduces
        # the engine as it ran from Zandvoort to Mexico City.
        self.field_calls = field_calls

        self.collector = LapCollector()
        self.advice: Advice | None = None
        self.events = 0
        self.started = time.monotonic()

        self._last_advice_at = 0.0
        self._last_advised_lap = -1
        self._busy = False
        # What the field pass needs, handed over by `_compute`: everything it
        # reads, taken while ingest is paused for the focus call, so the pass
        # never reads race state the feed is changing underneath it.
        self._field_job: tuple | None = None
        self._field_task: asyncio.Task | None = None
        self.field_logged = 0
        self.field_cut_short = 0
        self.field_last: dict[str, Any] | None = None

        self.logged = 0
        self.forecast_rows = 0
        self.log_failures = 0
        # Resolved once. It costs two subprocesses and cannot change while the
        # engine runs, and a race is not the place to shell out per lap.
        self._code_version = code_version()
        # Laps already written. `_compute` is gated to one run per lap, but a
        # reconnection mid-race replays the snapshot and can revisit a lap, and
        # a ledger that records the same lap twice is not a track record.
        #
        # Seeded from the files rather than started empty. A reconnection is
        # handled inside this process, but race_day.sh relaunches an engine that
        # dies, and a fresh process with empty sets would write every lap the
        # last one had logged a second time - into the same file, because the
        # session name is the same - and every score computed from it would
        # count those calls twice.
        self._logged_laps: set[int] = _laps_in(log)
        self._forecast_laps: set[int] = _laps_in(forecasts)
        self._field_logged: set[tuple[int, str]] = _field_calls_in(log)

        # Where each car started, so the screen can show positions gained
        # rather than only where everyone is now. Captured the first time a car
        # is seen classified, which for a race is the grid.
        self._grid: dict[str, int] = {}
        self._pace: PaceFit | None = None
        self._clean_laps = 0
        self._regime = TrackRegime()

    @property
    def state(self) -> RaceState:
        return self.collector.state

    async def run(self) -> None:
        """Consume the feed until it ends. Intended as a background task."""
        async for event in self.feed:
            # The clock starts when the packet lands, not when the decision
            # begins - the question the budget answers is how stale a published
            # recommendation is, and folding is part of that even though it is
            # microseconds against the simulation's seconds.
            arrived = time.perf_counter()
            self.collector.apply(event)
            fold = time.perf_counter() - arrived
            self.events += 1
            for number, car in self.collector.state.cars.items():
                if car.position is not None and number not in self._grid:
                    self._grid[number] = car.position
            await self._maybe_advise(arrived=arrived, fold=fold, event=event)
        if self._field_task is not None:
            await self._field_task

    async def _maybe_advise(
        self,
        *,
        arrived: float | None = None,
        fold: float = 0.0,
        event: Any = None,
    ) -> None:
        state = self.state
        now = time.monotonic()
        if state.lap <= 0 or not state.cars:
            return
        if state.lap == self._last_advised_lap:
            return
        if self._busy:
            return
        if now - self._last_advice_at < MIN_SECONDS_BETWEEN_ADVICE:
            return

        self._busy = True
        self._last_advice_at = now
        self._last_advised_lap = state.lap
        self._field_job = None
        started = time.perf_counter()
        try:
            # Off the event loop, so the screen and its websocket stay live
            # through the second a decision takes. Not off the *feed*: `run`
            # awaits this before reading the next message, so ingest pauses for
            # the focus call. That is a second a lap, it has been so in every
            # race recorded, and it means the call sees a state nothing is
            # changing underneath it.
            self.advice = await asyncio.to_thread(self._compute, state.lap)
        except Exception:
            log.exception("advice failed on lap %s", state.lap)
        else:
            self._record_latency(
                state.lap, arrived=arrived, fold=fold, started=started, event=event
            )
            # The focus call is published and timed. The field runs beside the
            # feed rather than in front of it: inline, its fifteen to twenty
            # seconds a lap would leave F1's connection unread for that long.
            if self._field_job is not None:
                await self._start_field(self._field_job)
        finally:
            self._field_job = None
            self._busy = False

    async def _start_field(self, job: tuple) -> None:
        """Launch the field pass as a task, after the last one has finished.

        The last one stops between cars as soon as a new lap starts, so waiting
        for it costs at most the one car it was on.
        """
        previous = self._field_task
        if previous is not None and not previous.done():
            await previous
        self._field_task = asyncio.create_task(self._run_field(job))

    async def _run_field(self, job: tuple) -> None:
        try:
            await asyncio.to_thread(self._advise_field, *job)
        except Exception:
            log.exception("field calls failed on lap %s", job[0])

    def _record_latency(
        self,
        lap: int,
        *,
        arrived: float | None,
        fold: float,
        started: float,
        event: Any,
    ) -> None:
        """One trip through the pipeline, timed end to end.

        `lag` is kept separate and never folded into the total: it measures F1's
        pipeline and the internet, not this engine, and adding it would produce a
        flattering-sounding number that this machine cannot be held to.
        """
        if self.latency is None:
            return

        # A refused cycle - no usable pace fit yet - runs no simulation and costs
        # microseconds. Counting those as decisions would put a fifth of the
        # samples in the sub-millisecond bucket and halve the reported median
        # with work that never happened. The budget is about published calls.
        advice = self.advice
        if advice is None or advice.refused or not advice.call:
            return

        finished = time.perf_counter()

        # Lag only means something against a live feed. On a replay the
        # timestamps are days old, so the "lag" is the age of the recording - a
        # spectacular-looking number measuring nothing.
        lag: float | None = None
        stamp = getattr(event, "timestamp", None)
        if stamp is not None and isinstance(self.feed, SignalRFeed):
            try:
                lag = max(0.0, (datetime.now(UTC) - stamp.replace(tzinfo=UTC)).total_seconds())
            except (TypeError, ValueError, AttributeError):
                lag = None
        self._adapt_sims(finished - started)
        self.latency.record(
            LatencySample(
                lap=lap,
                fold=fold,
                decide=finished - started,
                total=(finished - arrived) if arrived is not None else (finished - started),
                lag=lag,
            )
        )

    def _adapt_sims(self, took: float) -> None:
        """Scale the simulation count to hold the latency budget.

        `PLAN.md` §10 names this as the mitigation for the simulation being too
        slow to run live, with the instruction to measure before optimising.
        Measured: at a fixed 1,500 simulations the Dutch GP ran p50 1.25s and p99
        3.22s against a 2s budget, missing it on 13 of 49 decisions.

        Cost is close to linear in the number of simulations, so the correction
        is just a ratio - damped, because controlling on the last decision while
        being judged on the tail otherwise oscillates: one slow lap halves the
        count and the next doubles it straight back.

        It never exceeds the configured count: a budget is not a licence to spend
        more than was asked for.
        """
        if self.latency is None or took <= 0:
            return
        budget = self.latency.budget
        if budget <= 0:
            return

        wanted = self.sims * (budget * BUDGET_TARGET) / took
        wanted = min(wanted, float(self.max_sims))
        adjusted = self.sims + ADAPT_DAMPING * (wanted - self.sims)
        target = int(max(MIN_SIMS, min(self.max_sims, round(adjusted))))

        if target < self.sims:
            log.info("latency %.2fs over budget - simulations %d -> %d", took, self.sims, target)
        self.sims = target
        # Flag rather than hide it: at the floor the budget is being missed by
        # the model being too expensive, not by the controller being slow.
        self.sims_floor_hit = self.sims_floor_hit or (target == MIN_SIMS and took > budget)

    def _waiting_reason(self, clean: int) -> str:
        """Why there is no fit yet, in terms of what the track is doing.

        "Not enough clean laps" is true in a wet race and says nothing. The
        engine sat through the whole of the 2026 Bahrain GP in Malaysia reporting
        symptoms - a pace spread, a trend - of a cause it never named.
        """
        regime = self._regime
        if regime.currently_wet or regime.still_drying:
            return regime.describe()
        if regime.was_wet:
            return (
                f"the track dried on lap {regime.dry_from} and only {clean} clean laps "
                "have been run since - not enough to fit a pace model yet"
            )
        return "not enough clean laps to fit a pace model yet"

    def _pick_driver(self, entries: list) -> Any:
        wanted = self.requested_driver
        if wanted:
            for entry in entries:
                if entry.tla.upper() == wanted or entry.driver == wanted:
                    return entry
        return entries[0] if entries else None

    def _compute(self, lap: int) -> Advice | None:
        state = self.state
        clean, report = filter_laps(
            self.collector.laps, CleanLapConfig(exclude_traffic=not self.dirty_air)
        )
        self._clean_laps = len(clean)
        self._regime = report.regime
        pace: PaceFit | None = fit_pace(
            clean,
            prior=self.degradation,
            circuit=state.circuit,
            total_laps=state.total_laps,
            dirty_air=self.dirty_air,
        )
        self._pace = pace if (pace and pace.usable) else None

        if pace is None:
            return Advice(
                lap=lap,
                driver="",
                tla=self.requested_driver or "—",
                call="",
                decisive=False,
                expected_position=0.0,
                margin=0.0,
                computed_at=time.time(),
                refused=self._waiting_reason(len(clean)),
            )
        if not pace.usable:
            # Early in a race the design is not identified. Publishing a
            # confident number from it is worse than publishing nothing.
            return Advice(
                lap=lap,
                driver="",
                tla=self.requested_driver or "—",
                call="",
                decisive=False,
                expected_position=0.0,
                margin=0.0,
                computed_at=time.time(),
                refused="; ".join(pace.unusable_reasons),
            )

        entries = entries_from_state(state, pace)
        target = self._pick_driver(entries)
        if target is None:
            return None

        total = state.total_laps or lap + 20
        config = tuned(
            SimConfig(n_sims=self.sims),
            state.circuit,
            overtaking=self.overtaking,
            neutralisation=self.neutralisation,
            pace_error=self.pace_error,
        )
        recommendation = evaluate_actions(
            entries,
            our_driver=target.driver,
            from_lap=lap,
            total_laps=total,
            circuit=state.circuit,
            pace=pace,
            hazard=self.hazard,
            attrition=self.attrition,
            pit_loss=self.pit_loss,
            config=config,
            rivals=self.rivals,
        )
        threats = undercut_threats(
            entries,
            our_driver=target.driver,
            from_lap=lap,
            total_laps=total,
            circuit=state.circuit,
            pace=pace,
            hazard=self.hazard,
            attrition=self.attrition,
            pit_loss=self.pit_loss,
            our_pit_lap=recommendation.best.pit_lap,
            config=config,
            rivals=self.rivals,
        )

        self._record(recommendation, state, total)
        self._forecast(entries, state, config, total)
        if self.field_calls and self._ledger_open(state):
            out = frozenset(n for n, car in state.cars.items() if car.retired or car.stopped)
            self._field_job = (lap, entries, target.driver, total, config, pace, out)

        return Advice(
            lap=lap,
            driver=target.driver,
            tla=target.tla,
            call=recommendation.best.label,
            decisive=recommendation.decisive,
            expected_position=recommendation.best.mean_position,
            margin=recommendation.margin,
            options=[
                {
                    "label": o.label,
                    "expected": round(o.mean_position, 2),
                    "top3": round(o.p_top3, 3),
                    "points": round(o.p_points, 3),
                    "retire": round(o.p_retire, 3),
                }
                for o in recommendation.outcomes[:6]
            ],
            distribution=recommendation.best.distribution,
            extrapolated=recommendation.best.extrapolated,
            threats=[
                {"tla": t.tla, "gap": round(t.gap, 1), "probability": round(t.probability, 3)}
                for t in threats
            ],
            computed_at=time.time(),
        )

    def _record(self, recommendation: Any, state: RaceState, total_laps: int) -> None:
        """Write the call to the ledger and commit it, before the lap it covers.

        This runs inside `_compute`, which is already on a worker thread, so the
        git subprocess cannot stall ingest.

        Three guards keep the ledger honest rather than merely full:

        **A race only.** `total_laps` is set by the `LapCount` topic, which
        practice and qualifying never send, so a dashboard left running through
        FP1 records nothing. `session_type` is checked too where the feed gives
        it. Both are lifted by `rehearsal`, which exists precisely to drive this
        path from a practice session - and which the CLI pairs with a forced
        `commit=False` and a "rehearsal of ..." source, so nothing written under
        it can be mistaken for a call made on a race.

        **Once per lap.** A mid-race reconnection replays the state snapshot and
        can walk back over a lap already advised. Logging it twice would double-
        count that call in every score computed from the file afterwards.

        **Never fatal.** A prediction that cannot be written must not take the
        race engine down with it; the screen keeps working and the failure is
        surfaced in the snapshot instead.
        """
        if not self._ledger_open(state):
            return
        if recommendation.lap in self._logged_laps:
            return

        try:
            self.log.record(
                prediction_from(
                    recommendation,
                    session=self.log.session,
                    circuit=state.circuit,
                    # In a rehearsal this is the synthetic horizon the
                    # simulation actually ran against, not a real race length.
                    # Writing state.total_laps here would put a 0 in the file and
                    # a horizon_lap of 0 with it.
                    total_laps=total_laps,
                    horizon=self.horizon,
                    unfitted=self._unfitted(state.circuit),
                    models=self._fingerprint(state.circuit),
                )
            )
        except Exception:
            self.log_failures += 1
            log.exception("could not log prediction at lap %s", recommendation.lap)
            return

        self._logged_laps.add(recommendation.lap)
        self.logged += 1

    def _ledger_open(self, state: RaceState) -> bool:
        """The race-only guard `_record` describes, shared with the field calls."""
        if self.log is None:
            return False
        if self.rehearsal:
            return True
        if state.total_laps <= 0:
            return False
        return not (state.session_type and state.session_type.lower() != "race")

    def _advise_field(
        self,
        lap: int,
        entries: list,
        focus: str,
        total_laps: int,
        config: SimConfig,
        pace: PaceFit,
        out: frozenset[str] = frozenset(),
    ) -> None:
        """Advise every other running car, then commit the lap's calls together.

        Every live call from Zandvoort to Mexico City was for the car in P1 - the
        car least likely to be told to stop - so after four races there was not
        one live "stop soon" to set against what a team did. The same decision,
        made for the rest of the field on the same lap from the same fit, is
        what supplies them. These are not the pit wall's call; they are marked
        `focus: false` and graded as their own group.

        Runs on a worker thread beside the feed, from the entries, fit and list
        of retired cars taken at the focus call. Gives way to the next lap: it
        checks between cars and stops when a new lap has started or
        `FIELD_SECONDS` have gone, so the next focus call waits for at most the
        one car already running. The order rotates with
        the lap, so a pass cut short leaves out different cars each time rather
        than always the back of the field.
        """
        state = self.state
        if not self._ledger_open(state):
            return
        # A car that is out has no strategy to advise, and scoring "stay out" for
        # it would pad the file with free correct answers.
        candidates = [
            entry
            for entry in entries
            if entry.driver != focus
            and entry.driver not in out
            and (lap, entry.driver) not in self._field_logged
        ]
        if not candidates:
            return
        shift = lap % len(candidates)
        candidates = candidates[shift:] + candidates[:shift]

        unfitted = self._unfitted(state.circuit)
        fingerprint = self._fingerprint(state.circuit)
        started = time.perf_counter()
        rows = []
        cut = ""
        for entry in candidates:
            if self.state.lap != lap:
                cut = f"lap {self.state.lap} started"
                break
            if time.perf_counter() - started > FIELD_SECONDS:
                cut = f"{FIELD_SECONDS:.0f} s spent"
                break
            try:
                recommendation = evaluate_actions(
                    entries,
                    our_driver=entry.driver,
                    from_lap=lap,
                    total_laps=total_laps,
                    circuit=state.circuit,
                    pace=pace,
                    hazard=self.hazard,
                    attrition=self.attrition,
                    pit_loss=self.pit_loss,
                    config=config,
                    rivals=self.rivals,
                )
                rows.append(
                    prediction_from(
                        recommendation,
                        session=self.log.session,
                        circuit=state.circuit,
                        total_laps=total_laps,
                        horizon=self.horizon,
                        unfitted=unfitted,
                        models=fingerprint,
                        focus=False,
                    )
                )
            except Exception:
                self.log_failures += 1
                log.exception("could not advise %s on lap %s", entry.tla, lap)

        took = time.perf_counter() - started
        if cut:
            self.field_cut_short += 1
            log.info(
                "field calls on lap %s cut short (%s): %d of %d cars in %.1fs",
                lap,
                cut,
                len(rows),
                len(candidates),
                took,
            )
        self.field_last = {
            "lap": lap,
            "cars": len(rows),
            "of": len(candidates),
            "seconds": round(took, 1),
            "cut": cut,
            "soon": [
                {"tla": r.tla, "call": r.call}
                for r in rows
                if (r.soon_margin or 0.0) >= DECISIVE_MARGIN
            ],
        }
        if not rows:
            return
        try:
            self.field_logged += self.log.record_lap(rows)
        except Exception:
            self.log_failures += 1
            log.exception("could not log field calls at lap %s", lap)
            return
        self._field_logged.update((lap, r.driver) for r in rows)

    def _fingerprint(self, circuit: str) -> str:
        """Which model is about to make this call.

        The commit is resolved once at construction, not per lap: it costs two
        subprocesses and cannot change while the engine runs.
        """
        return model_fingerprint(
            circuit=circuit,
            hazard=self.hazard,
            attrition=self.attrition,
            pit_loss=self.pit_loss,
            degradation=self.degradation,
            overtaking=self.overtaking,
            neutralisation=self.neutralisation,
            rivals=self.rivals,
            code=self._code_version,
        )

    def _unfitted(self, circuit: str) -> str:
        """Which per-circuit models have no history here.

        Delegates rather than reimplementing: this was a method with its own
        copy of the four `known_circuit` calls, and the backtest path - which
        writes the files most likely to be compared later - had no copy at all
        and wrote an empty string.
        """
        return unfitted_models(
            circuit=circuit,
            hazard=self.hazard,
            attrition=self.attrition,
            pit_loss=self.pit_loss,
            degradation=self.degradation,
            overtaking=self.overtaking,
        )

    def _forecast(
        self, entries: list, state: RaceState, config: SimConfig, total_laps: int
    ) -> None:
        """Log where every car is heading, not just the one being advised.

        One simulation covers the whole field - they are simulated jointly
        anyway - so this costs about a sixth of a second against the ~37 it would
        take to run a full recommendation for each car. That difference is the
        entire reason the calibration curve can exist: fifty leader-only calls
        cannot be calibrated, and a thousand spread across the grid can.

        Cars already out are skipped. "Where will a retired car finish" is not a
        forecast, and scoring it would pad the log with free correct answers.
        """
        if self.forecasts is None:
            return
        if not self.rehearsal:
            if state.total_laps <= 0:
                return
            if state.session_type and state.session_type.lower() != "race":
                return
        if state.lap in self._forecast_laps:
            return

        try:
            result = simulate(
                entries,
                from_lap=state.lap,
                total_laps=total_laps,
                circuit=state.circuit,
                pace=self._pace,
                hazard=self.hazard,
                attrition=self.attrition,
                pit_loss=self.pit_loss,
                config=config,
                rivals=self.rivals,
            )
            order = {
                entry.driver: i + 1
                for i, entry in enumerate(sorted(entries, key=lambda e: e.elapsed))
            }
            rows: list[Forecast] = []
            unfitted = self._unfitted(state.circuit)
            fingerprint = self._fingerprint(state.circuit)
            for index, entry in enumerate(result.drivers):
                column = result.positions[:, index]
                retired = (
                    float(result.retired[:, index].mean()) if result.retired is not None else 0.0
                )
                rows.append(
                    Forecast(
                        session=self.forecasts.session,
                        circuit=state.circuit,
                        lap=state.lap,
                        total_laps=total_laps,
                        driver=entry,
                        tla=result.tlas[index],
                        position=order.get(entry, 0),
                        expected_position=float(column.mean()),
                        median_position=float(np.median(column)),
                        p_win=float((column == 1).mean()),
                        p_top3=float((column <= 3).mean()),
                        p_points=float((column <= 10).mean()),
                        p_retire=retired,
                        n_sims=config.n_sims,
                        unfitted=unfitted,
                        models=fingerprint,
                    )
                )
            self.forecast_rows += self.forecasts.record_lap(rows)
        except Exception:
            self.log_failures += 1
            log.exception("could not forecast the field at lap %s", state.lap)
            return

        self._forecast_laps.add(state.lap)

    def _recent_laps(self, limit: int = 12) -> dict[str, list[float]]:
        """Last few clean-ish lap times per car, for the trend sparklines.

        Pit and neutralised laps are dropped: a 105-second in-lap in a series of
        85s laps flattens the sparkline into a single spike and hides the tyre
        trend the chart exists to show.
        """
        recent: dict[str, list[float]] = {}
        for lap in self.collector.laps:
            if lap.lap_time is None or lap.entered_pit or lap.exited_pit:
                continue
            if lap.was_neutralised:
                continue
            recent.setdefault(lap.driver, []).append(round(lap.lap_time, 3))
        return {k: v[-limit:] for k, v in recent.items()}

    def _model_summary(self) -> dict[str, Any] | None:
        """What the pace model currently believes, so the screen can show its
        working rather than only its conclusion."""
        pace = self._pace
        if pace is None:
            return None
        stop = None
        if self.pit_loss is not None:
            circuit = self.state.circuit
            stop = {
                "seconds": round(self.pit_loss.loss(circuit), 2),
                "expected": round(self.pit_loss.expected_loss(circuit), 2),
                "spread": round(self.pit_loss.spread_for(circuit), 2),
                "botch_rate": round(self.pit_loss.botch_rate, 3),
                "fitted": self.pit_loss.known_circuit(circuit),
                "races": self.pit_loss.races_at(circuit),
            }

        prior = None
        if self.degradation is not None:
            circuit = self.state.circuit
            # The factor alone cannot be read: 1.05x from three races and 1.05x
            # from one are the same number and not the same claim, and after the
            # disrupted-race filter several circuits rest on one.
            prior = {
                "factor": round(
                    self.degradation.circuit_factor.get(normalise_circuit(circuit), 1.0), 3
                ),
                "fitted": self.degradation.known_circuit(circuit),
                "races": self.degradation.circuit_races.get(normalise_circuit(circuit), 0),
                "pooled_races": self.degradation.n_races,
            }

        return {
            "clean_laps": self._clean_laps,
            "stints": pace.n_stints,
            "pit_loss": stop,
            "prior": prior,
            "trend": round(pace.race_lap_coef, 4),
            # How much of the trend is separable from tyre wear at all. Near one
            # the field is still on one stint and the two are one effect, which
            # is why the engine goes quiet through the opening third of a race.
            # Set when the race had a wet phase: the fit rests only on laps from
            # here on, and the screen should say so rather than imply the whole
            # race is behind the numbers.
            "dry_from": self._regime.dry_from if self._regime.was_wet else None,
            "age_lap_corr": round(pace.age_lap_correlation, 3),
            # The verdict travels with the number so the screen does not have to
            # keep its own copy of the threshold.
            "separable": pace.trend_error_per_kg <= MAX_TREND_ERROR,
            # What the verdict is read from: how well this race knows its own
            # trend, in s/kg. `age_lap_corr` is kept for the eye and decides
            # nothing since 14 October 2026.
            "trend_error": round(min(pace.trend_error_per_kg, 9.999), 4),
            "trend_error_limit": MAX_TREND_ERROR,
            "residual": round(pace.residual_std, 3),
            "r2": round(pace.r_squared, 3),
            # Seconds a lap lost on the gearbox of the car ahead, this race;
            # None when traffic laps were filtered out instead of fitted.
            "dirty_air": round(pace.dirty_air, 3) if pace.n_traffic_laps else None,
            "traffic_laps": pace.n_traffic_laps,
            "degradation": {
                compound.short: round(rate, 4)
                for compound, rate in sorted(pace.degradation.items(), key=lambda kv: -kv[1])
            },
            "warnings": list(pace.warnings),
        }

    def _risk(self) -> dict[str, Any] | None:
        """Safety-car risk over the rest of the race, from the fitted hazard."""
        state = self.state
        if self.hazard is None or not state.total_laps or state.lap <= 0:
            return None
        circuit, lap, total = state.circuit, state.lap, state.total_laps
        windows = {}
        for span in (5, 10, 20):
            end = min(total, lap + span)
            if end > lap:
                windows[str(span)] = round(
                    self.hazard.probability_within(circuit, lap + 1, end, total), 3
                )
        return {
            "circuit_factor": round(self.hazard.circuit_factor.get(circuit, 1.0), 2),
            "known_circuit": self.hazard.known_circuit(circuit),
            "windows": windows,
            "remaining": round(self.hazard.probability_within(circuit, lap + 1, total, total), 3),
        }

    def _ledger_summary(self) -> dict[str, Any] | None:
        """Whether calls are being committed, so the screen can show it.

        A silently disabled ledger during the one race it exists for is the
        expensive failure here - the race is not re-runnable - so this is on the
        dashboard rather than only in a log file.
        """
        if self.log is None and self.forecasts is None:
            return None
        if self.log is None:
            return {"forecasts": self.forecast_rows, "committing": self.forecasts.commit_enabled}
        return {
            "path": str(self.log.path),
            "written": self.logged,
            "field": self.field_logged,
            "field_cut_short": self.field_cut_short,
            "field_last": self.field_last,
            "forecasts": self.forecast_rows,
            "commits_failed": self.log.commit_failures,
            "write_failures": self.log_failures,
            "committing": self.log.commit_enabled,
        }

    def snapshot(self) -> dict[str, Any]:
        """Everything the browser needs, as plain JSON."""
        state = self.state
        recent = self._recent_laps()

        timed = [c.best_lap_time for c in state.cars.values() if c.best_lap_time]
        session_best = min(timed) if timed else None

        cars = []
        for car in state.running_order():
            if car.position is None and not car.tla:
                continue
            grid = self._grid.get(car.number)
            history = recent.get(car.number, [])
            cars.append(
                {
                    "position": car.position,
                    "tla": car.tla or car.number,
                    "number": car.number,
                    "team": car.team,
                    "compound": car.compound.short,
                    "age": car.tyre_age,
                    "last": round(car.last_lap_time, 3) if car.last_lap_time else None,
                    "best": round(car.best_lap_time, 3) if car.best_lap_time else None,
                    "fastest": bool(
                        car.best_lap_time and session_best and car.best_lap_time <= session_best
                    ),
                    "gap": car.gap_to_leader if _is_gap(car.gap_to_leader) else None,
                    "interval": car.interval if _is_gap(car.interval) else None,
                    "stops": car.pit_count,
                    "in_pit": car.in_pit,
                    "out": car.retired or car.stopped,
                    "gained": (grid - car.position) if (grid and car.position) else 0,
                    "stints": [
                        {"compound": st.compound.short, "laps": st.total_laps}
                        for st in car.stints
                        if st.total_laps > 0 or st is car.stints[-1]
                    ],
                    "trend": history,
                    "delta": (round(history[-1] - min(history), 3) if len(history) >= 3 else None),
                }
            )

        feed_stats: dict[str, Any] = {
            "events": self.events,
            "sims": self.sims,
            "sims_floor": self.sims_floor_hit,
        }
        if isinstance(self.feed, SignalRFeed):
            summary = self.feed.latency.summary()
            feed_stats.update(
                {
                    "frames": int(summary["frames"]),
                    "decode_p50_ms": round(summary["decode_p50"] * 1000, 2),
                    "decode_p99_ms": round(summary["decode_p99"] * 1000, 2),
                    "lag_p50": round(summary["lag_p50"], 2),
                    "live": True,
                }
            )
        else:
            feed_stats["live"] = False

        advice = None
        if self.advice is not None:
            advice = {
                "lap": self.advice.lap,
                "tla": self.advice.tla,
                "driver": self.advice.driver,
                "call": self.advice.call,
                "decisive": self.advice.decisive,
                "expected": round(self.advice.expected_position, 2),
                "margin": round(self.advice.margin, 2),
                "options": self.advice.options,
                "extrapolated": self.advice.extrapolated,
                "threats": self.advice.threats,
                "distribution": {str(k): round(v, 4) for k, v in self.advice.distribution.items()},
                "age": round(time.time() - self.advice.computed_at, 1)
                if self.advice.computed_at
                else None,
                "refused": self.advice.refused,
            }

        return {
            "session": state.session_name,
            "circuit": state.circuit,
            "lap": state.lap,
            "total_laps": state.total_laps,
            "progress": round(state.lap / state.total_laps, 4) if state.total_laps else 0.0,
            "track_status": state.track_status.name,
            "neutralised": state.track_status.is_neutralised,
            "weather": {
                "air": state.weather.air_temp,
                "track": state.weather.track_temp,
                "rain": state.weather.rainfall,
            },
            "session_best": round(session_best, 3) if session_best else None,
            "cars": cars,
            "advice": advice,
            "model": self._model_summary(),
            "risk": self._risk(),
            "feed": feed_stats,
            "ledger": self._ledger_summary(),
            "computing": self._busy,
        }
