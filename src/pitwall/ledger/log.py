"""Append-only log of predictions, committed as they are made.

Anyone can publish a model that looks good in hindsight. The only thing that
distinguishes this from a plausible story is evidence that the call was made
*before* the outcome was known, and git provides exactly that: a prediction
written and committed on lap 24 carries a commit timestamp no later edit can
forge without rewriting history in public.

Three rules keep that guarantee real:

**Append only.** The file is opened in append mode and never rewritten. A
prediction that turns out badly stays in the log; the accuracy report counts it.

**Commit immediately.** Not batched at the end of the race, when the results are
already known. Each prediction is committed as it is made, so the commit
timestamp is an independent witness to when it was written.

**Commit only this file.** Never `git add -A`. A prediction commit that also
sweeps up a source change would let a sceptic argue the model was edited to fit,
and they would be right to.
"""

from __future__ import annotations

import json
import subprocess
import threading
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pitwall.sim.decision import DECISIVE_MARGIN

# One git commit at a time, across every log in the process. The focus call, the
# field forecast and the field calls are committed from different worker threads
# and can overlap at a lap boundary; two `git commit`s at once fail on the index
# lock, and a failed commit is a call with no timestamp witness.
_GIT = threading.Lock()

DEFAULT_DIR = Path("predictions")


@dataclass(frozen=True)
class Prediction:
    """One recorded call, and enough context to grade it later.

    `horizon_lap` states when the claim becomes checkable. Without it a
    prediction is unfalsifiable - "they will finish well" can always be argued
    after the fact - so every entry has to name the lap by which reality will
    have settled the question.
    """

    session: str
    circuit: str
    lap: int
    total_laps: int
    driver: str
    tla: str
    position: int

    pit_lap: int
    compound: str
    expected_position: float
    margin: float
    decisive: bool
    p_top3: float
    p_points: float
    p_gain: float
    n_sims: int

    horizon_lap: int
    # False when the call is to run to the flag on the current tyre. Without
    # this the log cannot tell "pit on the last lap" from "do not pit again",
    # which are opposite calls that happen to share a lap number.
    stop: bool = True
    # True when the call depends on running a tyre older than anything observed
    # on that compound in this race. Recorded so the scorecard can separate
    # calls the evidence supports from calls that rest on extrapolation - they
    # are different claims and grading them together hides which is which.
    extrapolated: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    recorded_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    # Which per-circuit models had no history for this circuit and fell back to
    # the field average, as a sorted comma-separated list; "" when all four were
    # fitted. A call at a new circuit is a different claim from one at Monza -
    # the engine knows nothing track-specific there - and the scorecard cannot
    # separate them after the fact unless the row says so at the time. Madrid,
    # round 14, is the first circuit in this project with no history at all.
    unfitted: str = ""
    # Which model made the call: "<commit>/<params hash>". Two rows sharing it
    # were produced by the same code against the same fitted models at the same
    # circuit and are comparable; two that differ are not, however alike the
    # numbers look. `source` records where the *data* came from and that is only
    # half of provenance - comparing a 3 August backtest with a September one
    # showed 27 of 28 calls "differing", all of it model change.
    models: str = ""
    # Where the state behind this call came from: "live" for a call made against
    # F1's feed with the outcome still unknown, "replay of <file>" for one made
    # against a recording that already contains it. Stamped by the log rather
    # than the caller, because a caller that has to remember will eventually
    # not, and the two are indistinguishable once written.
    source: str = "live"
    note: str = ""
    # True for the car the dashboard is advising - the one on screen, timed
    # against the latency budget. False for the rest of the field, evaluated the
    # same way on the same lap once that call is out. Until November every live
    # call was for the car in P1, the car least likely to be told to stop, so no
    # live "stop soon" existed to grade; the field calls are what supply them.
    # Rows written before the field existed were all focus calls.
    focus: bool = True
    # Best stop within three laps against the best option that is not, in
    # places; positive means stop soon. See `Recommendation.soon_margin`. It is
    # what a call is graded on when set against a team's stop: `decisive` says
    # whether the exact option was clear, and a stop call is almost never clear
    # about the compound even when it is clear about the lap. None on rows
    # written before 3 November 2026.
    soon_margin: float | None = None

    @property
    def call(self) -> str:
        if not self.stop:
            return f"stay out on {self.compound}"
        when = "now" if self.pit_lap <= self.lap else f"lap {self.pit_lap}"
        return f"pit {when} on {self.compound}"

    def to_json(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True)
class Forecast:
    """Where one car is expected to finish, as of one lap.

    A *different claim* from a pit call, and kept in a different file for that
    reason. A recommendation says "do this"; a forecast says "this is where the
    race is heading" and is settled at the flag with no judgement required.

    Forecasts exist because a recommendation log cannot be calibrated. The engine
    advises one car - the pit wall only has one to advise - so a race yields
    around fifty calls, nearly all on a leader who was never going to move. Every
    `p_points` sits at 0.98, the baseline scores a perfect zero, and the
    reliability diagram has one populated bucket. Nothing about that is
    measurable.

    Forecasting the whole field costs one simulation instead of one per car
    (0.16s against 37s) because the field is simulated jointly anyway, and turns
    fifty concentrated claims into roughly a thousand spread across cars whose
    outcomes genuinely differ.
    """

    session: str
    circuit: str
    lap: int
    total_laps: int
    driver: str
    tla: str
    position: int

    expected_position: float
    p_win: float
    p_top3: float
    p_points: float
    p_retire: float
    n_sims: int

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    recorded_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    # See `Prediction.unfitted`.
    unfitted: str = ""
    # See `Prediction.models`.
    models: str = ""
    # See `Prediction.source`. It matters more here: the reliability diagram is
    # built from this file, so an unmarked replay would put a thousand rows made
    # against a known result underneath the project's most persuasive artifact.
    source: str = "live"
    # The median finishing position across the simulations. `expected_position`
    # is a mean, and absolute error rewards a median: a car with even odds of P3
    # or P9 has a mean of 6, a place it was never going to finish. Absent on rows
    # from before December 2026.
    median_position: float | None = None

    @property
    def horizon_lap(self) -> int:
        """A finishing-position claim is settled by the flag, and only then."""
        return self.total_laps

    def to_json(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"), sort_keys=True)


class ForecastLog:
    """Append-only field forecasts, committed one lap at a time.

    A lap's worth of forecasts is one commit, not twenty-two. The timestamp is
    the evidence and every row in a lap shares it, so a commit per row would add
    nothing but noise to `git log`.
    """

    def __init__(
        self,
        session: str,
        *,
        directory: Path | str = DEFAULT_DIR,
        commit: bool = True,
        repo: Path | str | None = None,
        source: str = "live",
    ) -> None:
        self.session = session
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / f"{_slug(session)}-forecasts.jsonl"
        self.commit_enabled = commit
        self.repo = Path(repo) if repo else Path.cwd()
        self.source = source
        self.written = 0
        self.commit_failures = 0

    def record_lap(self, forecasts: list[Forecast]) -> int:
        """Append a lap's forecasts and commit them together."""
        if not forecasts:
            return 0
        stamped = [replace(forecast, source=self.source) for forecast in forecasts]
        with self.path.open("a", encoding="utf-8") as handle:
            for forecast in stamped:
                handle.write(forecast.to_json() + "\n")
        self.written += len(stamped)

        if self.commit_enabled:
            self._commit(stamped)
        return len(stamped)

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def _commit(self, forecasts: list[Forecast]) -> None:
        lap = forecasts[0].lap
        leader = min(forecasts, key=lambda f: f.expected_position)
        message = (
            f"forecast: lap {lap} - {len(forecasts)} cars\n\n"
            f"{leader.tla} expected P{leader.expected_position:.2f} "
            f"({leader.p_win:.0%} win, {leader.n_sims:,} sims).\n"
            f"Settled at the flag, lap {forecasts[0].total_laps}."
        )
        try:
            with _GIT:
                subprocess.run(
                    ["git", "add", "--", str(self.path)],
                    cwd=self.repo,
                    check=True,
                    capture_output=True,
                    timeout=20,
                )
                subprocess.run(
                    ["git", "commit", "-m", message, "--only", "--", str(self.path)],
                    cwd=self.repo,
                    check=True,
                    capture_output=True,
                    timeout=20,
                )
        except (subprocess.SubprocessError, OSError):
            self.commit_failures += 1


class PredictionLog:
    """Writes predictions to a JSONL file and commits each one."""

    def __init__(
        self,
        session: str,
        *,
        directory: Path | str = DEFAULT_DIR,
        commit: bool = True,
        repo: Path | str | None = None,
        source: str = "live",
    ) -> None:
        self.session = session
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / f"{_slug(session)}.jsonl"
        self.commit_enabled = commit
        self.repo = Path(repo) if repo else Path.cwd()
        self.source = source
        self.written = 0
        self.commit_failures = 0

    def record(self, prediction: Prediction) -> Prediction:
        """Append a prediction and commit it. Returns what was written."""
        stamped = replace(prediction, source=self.source)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(stamped.to_json() + "\n")
        self.written += 1

        if self.commit_enabled:
            self._commit(stamped)
        return stamped

    def record_lap(self, predictions: list[Prediction]) -> int:
        """Append a lap's field calls and commit them together.

        One commit for the lap rather than one per car: twenty-one commits a lap
        is fifteen hundred a race, and each is a git subprocess on the machine
        running the race. The commit still lands before the lap it covers.
        """
        if not predictions:
            return 0
        stamped = [replace(prediction, source=self.source) for prediction in predictions]
        with self.path.open("a", encoding="utf-8") as handle:
            for prediction in stamped:
                handle.write(prediction.to_json() + "\n")
        self.written += len(stamped)

        if self.commit_enabled:
            soon = [p for p in stamped if (p.soon_margin or 0.0) >= DECISIVE_MARGIN]
            named = ", ".join(f"{p.tla} {p.call}" for p in soon[:4]) or "none"
            message = (
                f"predict: lap {stamped[0].lap} - {len(stamped)} more cars\n\n"
                f"Clear call to stop within 3 laps: {named}.\n"
                f"Checkable by lap {max(p.horizon_lap for p in stamped)}."
            )
            self._git_commit(message)
        return len(stamped)

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def _commit(self, prediction: Prediction) -> None:
        message = (
            f"predict: {prediction.tla} lap {prediction.lap} - {prediction.call}\n\n"
            f"P{prediction.position} now, expected P{prediction.expected_position:.2f} "
            f"({prediction.n_sims:,} sims, margin {prediction.margin:+.2f}).\n"
            f"Checkable by lap {prediction.horizon_lap}."
        )
        self._git_commit(message)

    def _git_commit(self, message: str) -> None:
        try:
            # Stage only the log. Sweeping up source changes in the same commit
            # would let a sceptic argue the model was tuned to fit, and the whole
            # point of this file is that they cannot.
            with _GIT:
                subprocess.run(
                    ["git", "add", "--", str(self.path)],
                    cwd=self.repo,
                    check=True,
                    capture_output=True,
                    timeout=20,
                )
                subprocess.run(
                    ["git", "commit", "-m", message, "--only", "--", str(self.path)],
                    cwd=self.repo,
                    check=True,
                    capture_output=True,
                    timeout=20,
                )
        except (subprocess.SubprocessError, OSError):
            # A failed commit must never take the race engine down with it. The
            # prediction is already on disk; only the timestamp witness is lost.
            self.commit_failures += 1


def _slug(text: str) -> str:
    keep = [c.lower() if c.isalnum() else "-" for c in text.strip()]
    slug = "".join(keep)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-") or "session"


def prediction_from(
    recommendation: Any,
    *,
    session: str,
    circuit: str,
    total_laps: int,
    horizon: int = 10,
    note: str = "",
    unfitted: str = "",
    models: str = "",
    focus: bool = True,
) -> Prediction:
    """Build a log entry from a `Recommendation`.

    `horizon` is how many laps ahead the call is claimed to hold for; the
    default of ten is roughly a pit window either side of the recommended stop.
    """
    best = recommendation.best
    return Prediction(
        session=session,
        circuit=circuit,
        lap=recommendation.lap,
        total_laps=total_laps,
        driver=recommendation.driver,
        tla=recommendation.tla,
        position=recommendation.current_position,
        pit_lap=best.pit_lap,
        compound=best.compound.short,
        expected_position=best.mean_position,
        margin=recommendation.margin,
        decisive=recommendation.decisive,
        p_top3=best.p_top3,
        p_points=best.p_points,
        p_gain=best.p_gain,
        n_sims=recommendation.n_sims,
        horizon_lap=min(recommendation.lap + horizon, total_laps),
        stop=best.stop,
        extrapolated=getattr(best, "extrapolated", False),
        unfitted=unfitted,
        models=models,
        note=note,
        focus=focus,
        soon_margin=getattr(recommendation, "soon_margin", None),
    )
