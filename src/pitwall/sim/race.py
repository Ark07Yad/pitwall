"""Monte Carlo race simulation.

Rolls the remainder of a race forward thousands of times and returns a
distribution over finishing positions. Everything the earlier phases fitted -
pace, fuel, degradation, safety-car hazard - feeds in here, and a pit
recommendation falls out of comparing distributions between candidate actions.

Vectorised over simulations rather than looped: state is held in `(n_sims,
n_cars)` arrays and every lap advances all of them at once. A pure-Python
implementation would run ~3M car-laps for a single decision, which is far too
slow to sit inside a live race; this runs a full race for 2,000 simulations in
well under a second.

Three modelling choices carry most of the realism.

**Track position is enforced.** Cars cannot pass through each other. A car that
catches the one ahead is held within `min_gap` unless it wins an overtake roll,
so a fast car stuck behind a slow one stays stuck - which is the entire reason
track position is worth anything, and the reason an undercut works.

**Safety cars compress the field; a VSC does not.** While a safety car is out
the field queues behind it, so gaps collapse to a few seconds and stay there: a
twenty-second lead evaporates, and a car that stops rejoins at the back of the
queue having lost places rather than time. A VSC holds every car to a delta and
leaves the gaps as they were, so a stop under one is cheaper than under green
and still costs time. Which kind each neutralisation is, how long it lasts and
what a stop under it costs are measured (`models/neutralisation.py`); until
November 2026 every one was a full safety car bunching the field once, on the
lap it came out.

**Rivals stop.** Given a `RivalStopModel`, every car without a fixed plan
stops when the measured odds say it would: by tyre, tyre age, stops made, race
distance left and whether the race is neutralised, and more readily on the lap
after the car behind it pitted. Until December 2026 no car but the one being
advised ever stopped, so a car that had not yet pitted was simulated to the flag
without paying for its stop.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from pitwall.models.attrition import AttritionModel
from pitwall.models.fuel import FuelModel
from pitwall.models.neutralisation import NeutralisationModel
from pitwall.models.overtaking import OvertakingModel
from pitwall.models.pace import PaceFit
from pitwall.models.pit_loss import PitLossModel
from pitwall.models.rival_stops import RivalStopModel
from pitwall.models.safety_car import HazardModel
from pitwall.state.models import Compound

RACING_COMPOUNDS: tuple[Compound, ...] = (Compound.SOFT, Compound.MEDIUM, Compound.HARD)

# Seconds to place a car behind for each lap it is down. Approximate on purpose -
# a lapped car is out of strategic contention and only its ordering matters.
LAPPED_PENALTY = 40.0
# Spacing used when the feed gives no usable gap for a car.
UNKNOWN_GAP_SPACING = 1.5

# Elapsed time assigned to a retired car so it sorts behind every finisher. Far
# larger than any plausible race, and retirements are then ordered among
# themselves by how far they got.
RETIRED_SENTINEL = 1e9


@dataclass(frozen=True)
class CarEntry:
    """A car's state at the moment the simulation takes over."""

    driver: str
    tla: str
    base_pace: float
    compound: Compound = Compound.MEDIUM
    tyre_age: int = 0
    stops: int = 0
    elapsed: float = 0.0
    # Lap this car is expected to pit next; None means it is not planning to.
    planned_pit: int | None = None
    planned_compound: Compound = Compound.HARD
    # The car's stops are decided for it - the car being advised, whose options
    # are being compared - rather than drawn from a rival model.
    plan_fixed: bool = False


@dataclass(frozen=True)
class SimConfig:
    n_sims: int = 2000
    seed: int | None = 7

    # Time lost pitting under green: pit lane transit plus the stop itself.
    # Circuit-specific and the most stable constant in the sport.
    pit_loss: float = 20.0
    pit_loss_sd: float = 1.2
    # A stop under a safety car costs less, because the field is crawling. Set
    # per race from measured stops by `tuned`; these are the old hand-set values.
    sc_pit_discount: float = 0.55
    vsc_pit_discount: float = 0.55
    # Share of neutralisations that are a VSC rather than a safety car. Zero is
    # the old behaviour: every one a safety car.
    vsc_share: float = 0.0

    # Residual lap-time scatter, from the pace fit.
    lap_noise: float = 0.7
    # How wrong each car's fitted pace may be, s/lap: drawn once per car per
    # simulated race and held for the rest of it. The fit's driver pace is an
    # estimate, and treating it as exact moves cars about the order with more
    # confidence than the estimate supports. Zero is the simulation as it was
    # until December 2026.
    pace_sd: float = 0.0

    # Following closer than this is not possible without passing.
    min_gap: float = 0.8
    # Per-lap chance of clearing the car ahead, before the pace-delta term.
    overtake_base: float = 0.18
    # Extra chance per second per lap of pace advantage.
    overtake_per_second: float = 0.35

    # A safety car lap costs roughly this much over a green one.
    sc_lap_penalty: float = 32.0
    # Once out, the chance it comes in at the end of any given lap.
    sc_end_chance: float = 0.28
    vsc_end_chance: float = 0.28
    # Spacing the field is bunched to behind the safety car.
    sc_gap: float = 1.6

    # Spread on when a car with a planned stop actually takes it.
    rival_pit_jitter: int = 3

    # Retirement risk is far lower behind a safety car: the field is crawling in
    # single file, which is when cars are least likely to be lost.
    sc_attrition_factor: float = 0.25


@dataclass
class SimResult:
    """Finishing-position distribution for every car."""

    drivers: list[str]
    tlas: list[str]
    positions: np.ndarray  # (n_sims, n_cars), 1-based finishing position
    sc_deployed: np.ndarray  # (n_sims,) count of safety cars in the run
    retired: np.ndarray | None = None  # (n_sims, n_cars) bool, did not finish
    config: SimConfig = field(default_factory=SimConfig)

    def index_of(self, driver: str) -> int:
        return self.drivers.index(driver)

    def mean_position(self, driver: str) -> float:
        return float(self.positions[:, self.index_of(driver)].mean())

    def position_probabilities(self, driver: str) -> dict[int, float]:
        column = self.positions[:, self.index_of(driver)]
        values, counts = np.unique(column, return_counts=True)
        return {int(v): float(c / len(column)) for v, c in zip(values, counts, strict=False)}

    def probability_top(self, driver: str, n: int) -> float:
        return float((self.positions[:, self.index_of(driver)] <= n).mean())

    def probability_ahead_of(self, driver: str, rival: str) -> float:
        ours = self.positions[:, self.index_of(driver)]
        theirs = self.positions[:, self.index_of(rival)]
        return float((ours < theirs).mean())

    def probability_retired(self, driver: str) -> float:
        if self.retired is None:
            return 0.0
        return float(self.retired[:, self.index_of(driver)].mean())

    def probability_finished(self, driver: str) -> float:
        return 1.0 - self.probability_retired(driver)


def _compound_index(compound: Compound) -> int:
    try:
        return RACING_COMPOUNDS.index(compound)
    except ValueError:
        return RACING_COMPOUNDS.index(Compound.MEDIUM)


def _lap_time_terms(
    entries: list[CarEntry], pace: PaceFit
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Base pace per car, plus degradation slope, cliff and offset per compound.

    The cliff is zero for any compound the fit could not identify one for, which
    reduces exactly to the linear behaviour this had before.
    """
    base = np.array([e.base_pace for e in entries], dtype=float)
    degradation = np.array([pace.degradation.get(c, 0.05) for c in RACING_COMPOUNDS], dtype=float)
    curvature = np.array(
        [pace.degradation_curvature.get(c, 0.0) for c in RACING_COMPOUNDS], dtype=float
    )
    offset = np.array([pace.compound_offset.get(c, 0.0) for c in RACING_COMPOUNDS], dtype=float)
    return base, degradation, curvature, offset


def _apply_track_position(
    elapsed: np.ndarray,
    order: np.ndarray,
    pace_delta: np.ndarray,
    free_pass: np.ndarray,
    config: SimConfig,
    rng: np.random.Generator,
) -> None:
    """Stop cars driving through each other.

    `order` must be the running order from the *start* of the lap, before this
    lap's times were added. Re-deriving it from the updated times instead lets
    any car that gained more than the gap in a single lap swap position for
    free - no overtake required - which quietly removes the entire cost of being
    stuck in traffic.

    Walks that order from the front. A car inside `min_gap` of the one ahead
    either completes an overtake, with odds rising in its pace advantage, or is
    pinned just behind.

    `free_pass` marks cars that pitted this lap. They are in the pit lane and
    defend nothing, so everyone streams past without a roll; without the
    exemption a car that had just stopped would still hold up the field it was
    nominally ahead of.

    One approximation: the order is only walked once, so a car that drops many
    places in a single lap is not re-compared against its new neighbours. The
    error is bounded by one lap of movement and matters far less than the
    constraint it is enforcing.
    """
    n_sims, n_cars = elapsed.shape
    rows = np.arange(n_sims)

    for rank in range(1, n_cars):
        ahead = order[:, rank - 1]
        behind = order[:, rank]
        gap = elapsed[rows, behind] - elapsed[rows, ahead]

        caught = (gap < config.min_gap) & ~free_pass[rows, ahead]
        if not caught.any():
            continue

        advantage = np.maximum(0.0, pace_delta[rows, ahead] - pace_delta[rows, behind])
        chance = np.clip(config.overtake_base + config.overtake_per_second * advantage, 0.0, 0.95)
        passes = caught & (rng.random(n_sims) < chance)
        held = caught & ~passes

        # Held up: pinned to the minimum following distance.
        if held.any():
            elapsed[rows[held], behind[held]] = elapsed[rows[held], ahead[held]] + config.min_gap
        # Through: emerges just in front, and the pair swap in the order.
        if passes.any():
            elapsed[rows[passes], behind[passes]] = elapsed[rows[passes], ahead[passes]] - 0.1
            order[rows[passes], rank - 1], order[rows[passes], rank] = (
                behind[passes],
                ahead[passes],
            )


def simulate(
    entries: list[CarEntry],
    *,
    from_lap: int,
    total_laps: int,
    circuit: str,
    pace: PaceFit,
    hazard: HazardModel | None = None,
    attrition: AttritionModel | None = None,
    fuel: FuelModel | None = None,
    pit_loss: PitLossModel | None = None,
    config: SimConfig | None = None,
    rivals: RivalStopModel | None = None,
) -> SimResult:
    """Run the race from `from_lap` to the flag, `config.n_sims` times.

    With `rivals`, every car whose plan is not fixed and that is on a slick
    tyre stops when the model says it would. Without, only planned stops are
    made, which is what this did until December 2026.
    """
    cfg = config or SimConfig()
    if not entries:
        raise ValueError("no cars to simulate")
    if from_lap > total_laps:
        raise ValueError("from_lap is past the end of the race")

    rng = np.random.default_rng(cfg.seed)
    n_sims, n_cars = cfg.n_sims, len(entries)

    base, degradation, curvature, offset = _lap_time_terms(entries, pace)

    # Pit loss is circuit-specific and varies by about nine seconds across the
    # calendar, which is far more than the margin most pit calls turn on. A
    # fitted model supplies it - including the right tail from botched stops,
    # which a symmetric draw cannot represent. Without one, fall back to the flat
    # config value and a symmetric draw, which is what this did before.
    stop_cost = pit_loss.loss(circuit) if pit_loss is not None else cfg.pit_loss
    stop_cost_sd = pit_loss.spread_for(circuit) if pit_loss is not None else cfg.pit_loss_sd

    # Two ways to get the per-lap trend, and which one is right depends on what
    # is known. A fitted `race_lap_coef` is measured from this race and absorbs
    # track evolution as well as fuel, so prefer it. Passing a `FuelModel`
    # overrides it with physics - the live case on lap 5, where no fit exists
    # yet but the tank is still emptying.
    lap_trend = (
        [fuel.penalty(lap) for lap in range(from_lap, total_laps + 1)]
        if fuel is not None
        else [pace.race_lap_coef * lap for lap in range(from_lap, total_laps + 1)]
    )

    elapsed = np.tile(np.array([e.elapsed for e in entries], dtype=float), (n_sims, 1))
    age = np.tile(np.array([e.tyre_age for e in entries], dtype=float), (n_sims, 1))
    compound = np.tile(
        np.array([_compound_index(e.compound) for e in entries], dtype=int), (n_sims, 1)
    )
    stops = np.tile(np.array([e.stops for e in entries], dtype=int), (n_sims, 1))

    # Rivals do not execute a plan to the lap. Jitter each intended stop so the
    # answer reflects a spread of opponent behaviour rather than one guess.
    planned = np.full((n_sims, n_cars), -1, dtype=int)
    planned_compound = np.tile(
        np.array([_compound_index(e.planned_compound) for e in entries], dtype=int),
        (n_sims, 1),
    )
    for i, entry in enumerate(entries):
        if entry.planned_pit is None:
            continue
        jitter = rng.integers(-cfg.rival_pit_jitter, cfg.rival_pit_jitter + 1, size=n_sims)
        planned[:, i] = np.clip(entry.planned_pit + jitter, from_lap, total_laps)

    # Cars whose stops the rival model decides. A car on an intermediate or wet
    # tyre is left alone: when it changes is the weather's call, not a strategy.
    free = np.array(
        [
            e.planned_pit is None and not e.plan_fixed and e.compound in RACING_COMPOUNDS
            for e in entries
        ]
    )
    modelled = rivals is not None and bool(free.any())
    # Cars whose immediate follower, within reach, pitted on the lap before.
    covering = np.zeros((n_sims, n_cars), dtype=bool)
    sim_rows = np.arange(n_sims)[:, None]

    # Drawn only when asked for, so a configuration without it consumes the
    # random stream exactly as it did before it existed.
    pace_error = rng.normal(0.0, cfg.pace_sd, size=(n_sims, n_cars)) if cfg.pace_sd > 0 else 0.0

    # Neutralised at all, and of those, by a VSC rather than a safety car.
    sc_active = np.zeros(n_sims, dtype=bool)
    vsc_active = np.zeros(n_sims, dtype=bool)
    sc_count = np.zeros(n_sims, dtype=int)
    # Cars that have retired. Without this every car reaches the flag, and the
    # simulation can never promote anyone - which understates the chances of a
    # car further back precisely because roughly one in ten does not finish.
    retired = np.zeros((n_sims, n_cars), dtype=bool)
    retired_on = np.zeros((n_sims, n_cars), dtype=float)

    for lap in range(from_lap, total_laps + 1):
        # --- safety car ---
        if hazard is not None:
            rate = hazard.hazard(circuit, lap, total_laps)
            deployed = (~sc_active) & (rng.random(n_sims) < rate)
            sc_active |= deployed
            sc_count += deployed
            # Drawn only when VSCs are in play, so the default configuration
            # consumes the random stream exactly as it did before they were.
            if cfg.vsc_share > 0 and deployed.any():
                vsc_active |= deployed & (rng.random(n_sims) < cfg.vsc_share)
        else:
            deployed = np.zeros(n_sims, dtype=bool)

        # --- lap time ---
        green_pace = (
            base[None, :]
            + pace_error
            + lap_trend[lap - from_lap]
            + offset[compound]
            + degradation[compound] * age
            + curvature[compound] * age * age
        )
        lap_time = green_pace + rng.normal(0.0, cfg.lap_noise, size=(n_sims, n_cars))
        lap_time[sc_active] += cfg.sc_lap_penalty

        # Running order *before* this lap is added. The track-position rule is
        # enforced against this, not against the updated times.
        order_before = np.argsort(elapsed, axis=1)

        # --- pit stops ---
        pitting = (planned == lap) & (planned >= 0)
        if modelled and lap < total_laps:
            chance = rivals.probability(
                compound=compound,
                age=age,
                stops=stops,
                lap=lap,
                total_laps=total_laps,
                safety_car=(sc_active & ~vsc_active)[:, None],
                vsc=vsc_active[:, None],
                covering=covering,
                circuit=circuit,
            )
            drawn = free[None, :] & ~retired & (rng.random((n_sims, n_cars)) < chance)
            planned_compound = np.where(
                drawn, rivals.next_compound(compound, stops, total_laps - lap), planned_compound
            )
            pitting = pitting | drawn
            # The car directly ahead of one that stops now, if it is close
            # enough to be undercut, is the car that may respond next lap.
            ahead, behind = order_before[:, :-1], order_before[:, 1:]
            close = np.take_along_axis(elapsed, behind, 1) - np.take_along_axis(elapsed, ahead, 1)
            trigger = np.take_along_axis(pitting, behind, 1) & (close < rivals.cover_gap)
            covering = np.zeros((n_sims, n_cars), dtype=bool)
            covering[sim_rows, ahead] = trigger
        if pitting.any():
            if pit_loss is not None:
                cost = pit_loss.sample(rng, circuit, (n_sims, n_cars))
            else:
                cost = rng.normal(stop_cost, stop_cost_sd, size=(n_sims, n_cars))
            discount = np.where(vsc_active, cfg.vsc_pit_discount, cfg.sc_pit_discount)
            cost = np.where(sc_active[:, None], cost * discount[:, None], cost)
            lap_time = np.where(pitting, lap_time + cost, lap_time)

        # A retired car is parked: it stops accumulating time, so its lap time
        # must not be added and it cannot be overtaken or hold anyone up.
        lap_time = np.where(retired, 0.0, lap_time)
        elapsed += lap_time

        if pitting.any():
            age = np.where(pitting, 0.0, age + 1.0)
            compound = np.where(pitting, planned_compound, compound)
            stops = stops + pitting.astype(int)
            planned = np.where(pitting, -1, planned)
        else:
            age += 1.0

        # --- retirements ---
        if attrition is not None:
            rate = attrition.hazard(circuit, lap, total_laps)
            # A neutralised race is slow and single file, so cars are far less
            # likely to be lost while it is out.
            effective = np.where(sc_active, rate * cfg.sc_attrition_factor, rate)
            failing = (~retired) & (rng.random((n_sims, n_cars)) < effective[:, None])
            if failing.any():
                retired |= failing
                retired_on = np.where(failing, float(lap), retired_on)

        # --- track position ---
        # Pace delta drives overtaking odds: how much quicker a car would be on
        # clear track, ignoring the noise it happened to draw this lap.
        # Retired cars are off the track entirely, so they defend nothing.
        _apply_track_position(elapsed, order_before, -green_pace, pitting | retired, cfg, rng)

        # --- safety car bunching and restart ---
        # Every lap a safety car is out, not only the one it comes out on: the
        # queue keeps closing up behind it, so a car that stops under it rejoins
        # at the back having lost places, not time. A VSC never bunches. Retired
        # cars are left where they stopped and take no place in the queue.
        compress = sc_active & ~vsc_active
        if compress.any():
            rows = np.flatnonzero(compress)
            running = np.where(retired[rows], np.inf, elapsed[rows])
            order = np.argsort(running, axis=1)
            ranks = np.argsort(order, axis=1)
            leader = running.min(axis=1, keepdims=True)
            elapsed[rows] = np.where(retired[rows], elapsed[rows], leader + ranks * cfg.sc_gap)
        if sc_active.any():
            end_chance = np.where(vsc_active, cfg.vsc_end_chance, cfg.sc_end_chance)
            ending = sc_active & (rng.random(n_sims) < end_chance)
            sc_active &= ~ending
            vsc_active &= sc_active

    # Retired cars classify behind every finisher, ordered among themselves by
    # how far they got - which is how F1 actually classifies them.
    final = np.where(retired, RETIRED_SENTINEL + (total_laps - retired_on), elapsed)
    order = np.argsort(final, axis=1)
    positions = np.argsort(order, axis=1) + 1

    return SimResult(
        retired=retired,
        drivers=[e.driver for e in entries],
        tlas=[e.tla for e in entries],
        positions=positions,
        sc_deployed=sc_count,
        config=cfg,
    )


# How wrong a car's fitted pace is, relative to the field, over the next ten
# laps: the median across 16 races of 2026 (`scripts/measure_pace_noise.py`,
# `reports/pace-noise.json`), with the share a ten-lap mean of lap noise would
# give on its own taken out. On the season benchmark it improves top-3 Brier by
# 3.4% and points by 1.7%, each interval clear of zero, and moves no pit call.
PACE_ERROR_SD = 0.31


def tuned(
    config: SimConfig,
    circuit: str,
    *,
    overtaking: OvertakingModel | None = None,
    neutralisation: NeutralisationModel | None = None,
    pace_error: float | None = None,
) -> SimConfig:
    """The configuration for one race, with the measured numbers in place.

    Done once where a configuration is made rather than threaded through every
    call that runs the simulation: the numbers are per circuit and fixed for the
    race, which is what a configuration is for.
    """
    changes: dict[str, float] = {}
    if overtaking is not None:
        changes["overtake_base"] = overtaking.base_for(circuit)
        changes["overtake_per_second"] = overtaking.per_second
    if neutralisation is not None:
        changes.update(
            sc_pit_discount=neutralisation.sc_discount,
            vsc_pit_discount=neutralisation.vsc_discount,
            sc_end_chance=neutralisation.sc_end_chance,
            vsc_end_chance=neutralisation.vsc_end_chance,
            vsc_share=neutralisation.vsc_share_for(circuit),
        )
    if pace_error is not None:
        changes["pace_sd"] = pace_error
    return replace(config, **changes)


def entries_from_pace(
    pace: PaceFit,
    *,
    drivers: dict[str, str] | None = None,
    default_compound: Compound = Compound.MEDIUM,
) -> list[CarEntry]:
    """Build a starting grid from a fitted pace model, quickest car first."""
    names = drivers or {}
    ordered = sorted(pace.driver_pace.items(), key=lambda kv: kv[1])
    return [
        CarEntry(
            driver=driver,
            tla=names.get(driver, driver),
            base_pace=value,
            compound=default_compound,
            elapsed=index * 0.6,
        )
        for index, (driver, value) in enumerate(ordered)
    ]


def with_pit_plan(
    entries: list[CarEntry], lap: int, compound: Compound = Compound.HARD
) -> list[CarEntry]:
    """Give every car the same intended stop - a neutral baseline to vary from."""
    return [replace(e, planned_pit=lap, planned_compound=compound) for e in entries]


def entries_from_state(state, pace: PaceFit) -> list[CarEntry]:
    """Build a simulation grid from live race state.

    The **running order is authoritative**; gaps only refine the spacing within
    it. That ordering matters more than it looks, because `GapToLeader` is not
    reliably a gap: the leader's is blank or carries `"LAP 17"` (the lap it is
    on, not a deficit), a lapped car's is `"2L"`, and a car yet to be timed has
    none at all. An earlier version parsed the field and dropped anything
    unparseable to the back of the grid, which put the race leader 112 seconds
    behind the field in every simulation - and the engine then correctly
    concluded that a car running last would not finish on the podium.

    Elapsed times are therefore forced to be non-decreasing down the order: a
    car classified P4 can never be simulated ahead of P3.

    **Cars that are out are not on the grid.** Until December 2026 they were: a
    car stopped on track stayed in the running order with its fitted pace, was
    placed just behind the last runner, and was simulated overtaking cars that
    were still racing. One in eight entries across five 2026 races was such a
    car. Worse, a car out before it had a clean lap had no fitted pace and was
    given 0.0 s a lap - at Mexico City the live engine gave a retired Alonso a
    3.5% chance of winning. The flags are current, not sticky: a car repaired in
    the garage and sent back out is on the grid again from the lap it returns.

    A running car the fit has no pace for - every lap so far filtered out - takes
    the field's median, which says nothing about it either way.
    """
    from pitwall.laps.records import parse_interval, parse_laps_down

    cars = [
        c for c in state.running_order() if (c.tla or c.number) and not (c.retired or c.stopped)
    ]
    fitted = sorted(pace.driver_pace.values())
    typical = fitted[len(fitted) // 2] if fitted else 0.0
    entries: list[CarEntry] = []
    last = 0.0

    for index, car in enumerate(cars):
        gap = parse_interval(car.gap_to_leader)
        laps_down = parse_laps_down(car.gap_to_leader)

        if index == 0:
            # The leader defines the reference; its gap field never holds one.
            elapsed = 0.0
        elif laps_down:
            elapsed = last + LAPPED_PENALTY * laps_down
        elif gap is not None and gap >= last:
            elapsed = gap
        else:
            # No usable gap, or one that contradicts the order. Fall back to a
            # nominal spacing rather than trusting a field that disagrees with
            # the classification.
            elapsed = last + UNKNOWN_GAP_SPACING

        last = elapsed
        entries.append(
            CarEntry(
                driver=car.number,
                tla=car.tla or car.number,
                base_pace=pace.driver_pace.get(car.number, typical),
                compound=car.compound,
                tyre_age=car.tyre_age,
                stops=car.pit_count,
                elapsed=elapsed,
            )
        )
    return entries
