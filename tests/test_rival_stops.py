"""When the other cars stop: the measured hazard, and the simulation using it."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from pitwall.models.rival_stops import (
    AGE_KNOTS,
    FEATURES,
    PROGRESS_KNOTS,
    RivalStopModel,
    design,
    fit_logistic,
    hats,
    load_rival_stops,
)
from pitwall.models.safety_car import normalise_circuit
from pitwall.sim import SimConfig, evaluate_actions
from pitwall.state.models import Compound
from tests.test_sim import grid, pace_fit, run

MODEL = Path("data/history/rival_stops.json")


def flat(logit: float, **overrides: float) -> RivalStopModel:
    """A model whose stop odds are the same on every lap, whatever the tyre."""
    coefficients = dict.fromkeys(FEATURES, 0.0)
    for k in PROGRESS_KNOTS:
        coefficients[f"first_p{k}"] = logit
        coefficients[f"later_p{k}"] = logit
    coefficients.update(overrides)
    return RivalStopModel(coefficients=coefficients, circuit_offset={}, next_choice={})


def chance(model: RivalStopModel, **kwargs) -> float:
    args = dict(
        compound=np.array([1]),
        age=np.array([15]),
        stops=np.array([0]),
        lap=20,
        total_laps=50,
        safety_car=np.array([False]),
        vsc=np.array([False]),
        covering=np.array([False]),
        circuit="Test",
    )
    args.update(kwargs)
    return float(model.probability(**args)[0])


# -- the basis and the fit ---------------------------------------------


@pytest.mark.parametrize("knots", [PROGRESS_KNOTS, AGE_KNOTS])
def test_the_tents_sum_to_one_everywhere(knots):
    """A partition of unity, so the progress terms carry the intercept between them."""
    values = np.linspace(knots[0] - 5, knots[-1] + 5, 301)
    assert np.allclose(sum(hats(values, knots)), 1.0)


def test_the_fit_recovers_known_odds():
    rng = np.random.default_rng(3)
    x = np.column_stack([np.ones(40_000), rng.random(40_000) < 0.2])
    truth = np.array([-3.0, np.log(4.0)])
    y = (rng.random(40_000) < 1 / (1 + np.exp(-(x @ truth)))).astype(float)

    beta = fit_logistic(x, y, penalty=np.full(2, 1e-3))

    assert np.exp(beta[1]) == pytest.approx(4.0, rel=0.15)


def test_the_fit_does_not_diverge_on_a_condition_that_always_stops():
    """Complete separation: a column whose every row stopped. Undamped Newton ran off to inf."""
    x = np.column_stack([np.ones(200), np.r_[np.ones(10), np.zeros(190)]])
    y = np.r_[np.ones(10), (np.arange(190) % 20 == 0).astype(float)]

    beta = fit_logistic(x, y, penalty=np.full(2, 1e-3))

    assert np.all(np.isfinite(beta))


@pytest.mark.skipif(not MODEL.exists(), reason="fitted model not present")
def test_the_lap_table_agrees_with_the_basis_evaluated_directly():
    """The table indexes stint by row. Swapping the rows once made every car's
    first stint read as its second, which this would have caught."""
    model = load_rival_stops(MODEL)
    compound = np.array([0, 1, 2, 1, 2, 0])
    age = np.array([3, 15, 30, 22, 9, 60])
    stops = np.array([0, 0, 0, 1, 1, 2])
    sc = np.array([False, True, False, False, True, False])
    vsc = np.array([False, False, True, False, False, False])
    covering = np.array([True, False, False, True, False, False])

    table = model.probability(
        compound=compound,
        age=age,
        stops=stops,
        lap=31,
        total_laps=57,
        safety_car=sc,
        vsc=vsc,
        covering=covering,
        circuit="Sakhir",
    )
    columns = design(
        compound=compound,
        age=age,
        stops=stops,
        progress=np.full(6, 31 / 57),
        safety_car=sc,
        vsc=vsc,
        covering=covering,
    )
    logit = model.circuit_offset.get(normalise_circuit("Sakhir"), 0.0) + sum(
        model.coefficients[n] * c for n, c in zip(FEATURES, columns, strict=True)
    )
    assert np.allclose(table, 1 / (1 + np.exp(-logit)))


@pytest.mark.skipif(not MODEL.exists(), reason="fitted model not present")
def test_the_measured_model_says_what_the_data_said():
    """Stops are likelier on older tyres, under a safety car, and when covering."""
    model = load_rival_stops(MODEL)

    assert chance(model, age=np.array([25])) > chance(model, age=np.array([5]))
    assert chance(model, safety_car=np.array([True])) > 5 * chance(model)
    assert chance(model, covering=np.array([True])) > chance(model)
    # Past nine-tenths of the race, a car that has stopped rarely stops again.
    late = dict(lap=48, total_laps=50, stops=np.array([1]))
    assert chance(model, **late) < chance(model, lap=25, total_laps=50, stops=np.array([1]))


# -- the simulation ----------------------------------------------------


def test_without_a_rival_model_the_random_stream_is_unchanged():
    old = run(grid())
    new = run(grid(), rivals=None)
    assert np.array_equal(old.positions, new.positions)


def test_rivals_who_stop_fall_behind_a_car_whose_plan_is_fixed():
    """Odds near one: every free car stops every lap and drops away. The fixed car
    - the one being advised - is never made to stop, and wins every run."""
    entries = grid(4, gap=2.0)
    entries[-1] = replace(entries[-1], plan_fixed=True)

    result = run(entries, rivals=flat(8.0))

    assert result.probability_top(entries[-1].driver, 1) == 1.0


def test_a_car_on_intermediates_is_left_to_the_weather():
    entries = grid(4, gap=2.0)
    entries[-1] = replace(entries[-1], compound=Compound.INTERMEDIATE)

    result = run(entries, rivals=flat(8.0))

    assert result.probability_top(entries[-1].driver, 1) == 1.0


def test_with_no_chance_of_stopping_the_order_is_as_without_a_model():
    """Odds of zero draw numbers but stop nobody: the same race in distribution."""
    entries = grid(6)
    without = run(entries, config=SimConfig(n_sims=3000, seed=2))
    never = run(entries, config=SimConfig(n_sims=3000, seed=2), rivals=flat(-40.0))

    for e in entries:
        assert never.mean_position(e.driver) == pytest.approx(
            without.mean_position(e.driver), abs=0.1
        )


def test_a_rival_yet_to_stop_is_no_longer_ahead_for_free():
    """The bug this exists for. A car that has not stopped, leading one that has,
    used to run to the flag without paying for its stop."""
    car = grid(1)[0]
    unstopped = replace(car, driver="a", tla="A", stops=0, tyre_age=5, elapsed=0.0)
    stopped = replace(car, driver="b", tla="B", stops=1, tyre_age=5, elapsed=10.0)
    model = flat(-40.0, **{f"first_p{k}": -1.0 for k in PROGRESS_KNOTS})

    # No tyre wear, so the stop is all that separates them.
    level = pace_fit(
        degradation=dict.fromkeys((Compound.SOFT, Compound.MEDIUM, Compound.HARD), 0.0),
        offsets=dict.fromkeys((Compound.SOFT, Compound.MEDIUM, Compound.HARD), 0.0),
    )
    race = dict(from_lap=20, total_laps=50, pace=level)
    before = run([unstopped, stopped], **race)
    after = run([unstopped, stopped], **race, rivals=model)

    assert before.probability_top("a", 1) > 0.9
    assert after.probability_top("a", 1) < 0.2


def test_the_car_being_advised_keeps_the_option_it_was_given():
    """In a recommendation our car's stop is the thing being compared. If the
    rival model could add stops to it, staying out would not mean staying out."""
    entries = [replace(e, stops=1) for e in grid(3, gap=3.0)]
    rec = evaluate_actions(
        entries,
        our_driver=entries[0].driver,
        from_lap=40,
        total_laps=45,
        circuit="Test",
        pace=pace_fit(),
        config=SimConfig(n_sims=300, seed=1),
        rivals=flat(8.0),
    )
    stay = next(o for o in rec.outcomes if not o.stop)
    # Everyone else stops every lap; staying out cannot lose.
    assert stay.mean_position == 1.0
