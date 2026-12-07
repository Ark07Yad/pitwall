"""Pace uncertainty in the simulation, and the median finishing position."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from pitwall.ledger.score import score_forecasts
from pitwall.sim import SimConfig
from tests.test_sim import grid, run


def test_without_pace_error_the_random_stream_is_unchanged():
    """Zero draws nothing, so every result from before the term exists still stands."""
    old = run(grid(), config=SimConfig(n_sims=400))
    new = run(grid(), config=replace(SimConfig(n_sims=400), pace_sd=0.0))

    assert np.array_equal(old.positions, new.positions)


def test_pace_error_loosens_a_confident_order():
    """A car the fit calls quickest is less sure to win once the fit may be wrong."""
    entries = grid(spread=0.3, gap=1.0)
    exact = run(entries, config=SimConfig(n_sims=2000))
    uncertain = run(entries, config=replace(SimConfig(n_sims=2000), pace_sd=0.5))

    leader = entries[0].driver
    assert uncertain.probability_top(leader, 1) < exact.probability_top(leader, 1)


def test_pace_error_is_held_for_the_whole_race():
    """Drawn once per car per run, not per lap - a per-lap draw is just more lap noise.

    Over a long race, per-lap noise averages out and a fixed error does not, so
    the spread of the leader's finishing position keeps growing with distance.
    """
    entries = grid(spread=0.3, gap=1.0)
    config = replace(SimConfig(n_sims=2000), pace_sd=0.4)
    short = run(entries, config=config, total_laps=12)
    long = run(entries, config=config, total_laps=60)

    leader = entries[0].driver
    assert long.probability_top(leader, 1) < short.probability_top(leader, 1)


def row(lap: int, driver: str, *, mean: float, median: float | None, held: int) -> dict:
    out = {
        "lap": lap,
        "driver": driver,
        "position": held,
        "expected_position": mean,
        "p_win": 0.0,
        "p_top3": 0.0,
        "p_points": 1.0,
    }
    if median is not None:
        out["median_position"] = median
    return out


def test_the_median_is_scored_beside_the_mean():
    """Even odds of P3 or P9: the mean is 6, a place the car was never going to finish."""
    rows = [row(10, "1", mean=6.0, median=3.0, held=3)]
    card = score_forecasts(rows, {"1": 3})

    assert card.position_error == 3.0
    assert card.median_position_error == 0.0
    assert card.n_median == 1


def test_rows_without_a_median_are_left_out_of_it_not_counted_as_zero():
    rows = [
        row(10, "1", mean=4.0, median=None, held=4),
        row(10, "2", mean=5.0, median=7.0, held=5),
    ]
    card = score_forecasts(rows, {"1": 4, "2": 5})

    assert card.n_median == 1
    assert card.median_position_error == 2.0


def test_a_ledger_with_no_medians_reports_none():
    card = score_forecasts([row(10, "1", mean=4.0, median=None, held=4)], {"1": 4})

    assert card.median_position_error is None
    assert "Median position error" not in str(card)


def test_the_measured_pace_error_is_applied_where_a_race_is_configured():
    from pitwall.sim import PACE_ERROR_SD, tuned

    assert tuned(SimConfig(), "Monaco", pace_error=PACE_ERROR_SD).pace_sd == PACE_ERROR_SD
    assert tuned(SimConfig(), "Monaco").pace_sd == 0.0
