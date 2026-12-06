"""The dirty-air term: laps in traffic kept, and what traffic costs fitted per race."""

from __future__ import annotations

import dataclasses
import random

import pytest

from pitwall.laps import CleanLapConfig, filter_laps
from pitwall.models import fit_pace
from pitwall.models.pace import DIRTY_AIR_RANGE, dirty_air_exposure
from pitwall.state.models import Compound
from tests.test_models import synthetic_race

TRUTH = {Compound.SOFT: 0.12, Compound.MEDIUM: 0.08, Compound.HARD: 0.05}


def in_traffic(penalty: float, *, share: float = 0.5, seed: int = 3, noise: float = 0.0):
    """The synthetic race with a share of laps run behind another car.

    Each such lap is slowed by `penalty` times how deep into the wake it was,
    which is the shape the term assumes and the shape the corpus measured.
    """
    rng = random.Random(seed)
    laps = []
    for lap in synthetic_race(beta=-0.05, degradation=TRUTH, noise=noise):
        if rng.random() < share:
            gap = rng.uniform(0.1, 1.9)
            lap = dataclasses.replace(
                lap,
                interval=gap,
                lap_time=lap.lap_time + penalty * dirty_air_exposure(gap),
            )
        laps.append(lap)
    return laps


def test_exposure_is_a_ramp_inside_the_range_and_nothing_outside():
    assert dirty_air_exposure(0.0) == 1.0
    assert dirty_air_exposure(DIRTY_AIR_RANGE / 2) == pytest.approx(0.5)
    assert dirty_air_exposure(DIRTY_AIR_RANGE) == 0.0
    assert dirty_air_exposure(1.7) == 0.0


def test_an_unknown_gap_is_clear_air():
    """The leader and a lapped car have no gap to read; neither is in a wake."""
    assert dirty_air_exposure(None) == 0.0


def test_it_recovers_the_penalty_it_was_built_from():
    fit = fit_pace(in_traffic(0.8), dirty_air=True)

    assert fit is not None
    assert fit.dirty_air == pytest.approx(0.8, abs=1e-6)
    assert fit.race_lap_coef == pytest.approx(-0.05, abs=1e-6)
    for compound, rate in TRUTH.items():
        assert fit.degradation[compound] == pytest.approx(rate, abs=1e-6)
    assert fit.n_traffic_laps > 0


def test_it_recovers_the_penalty_through_noise():
    fit = fit_pace(in_traffic(0.8, noise=0.25), dirty_air=True)

    assert fit is not None
    assert fit.dirty_air == pytest.approx(0.8, abs=0.15)
    for compound, rate in TRUTH.items():
        assert fit.degradation[compound] == pytest.approx(rate, abs=0.02)


def test_without_the_term_traffic_laps_bias_driver_pace():
    """What the filter was protecting against, and what the term replaces it with.

    One driver spends every lap in another's wake. Read as clean-air laps, that
    driver looks slow by the average penalty; with the term, their clean-air
    pace comes back.
    """
    laps = [
        dataclasses.replace(lap, interval=0.3, lap_time=lap.lap_time + 0.7 * 0.7)
        if lap.driver == "4"
        else lap
        for lap in synthetic_race(beta=-0.05, degradation=TRUTH)
    ]
    # A second car in traffic on some laps, so the penalty is not one driver's
    # intercept under another name.
    laps = [
        dataclasses.replace(lap, interval=0.5, lap_time=lap.lap_time + 0.7 * 0.5)
        if lap.driver == "6" and lap.lap % 2
        else lap
        for lap in laps
    ]
    clean_air = fit_pace(synthetic_race(beta=-0.05, degradation=TRUTH))
    naive = fit_pace(laps)
    fitted = fit_pace(laps, dirty_air=True)

    gap = clean_air.driver_pace["4"] - clean_air.driver_pace["0"]
    assert naive.driver_pace["4"] - naive.driver_pace["0"] == pytest.approx(gap + 0.49, abs=1e-6)
    assert fitted.driver_pace["4"] - fitted.driver_pace["0"] == pytest.approx(gap, abs=1e-6)
    assert fitted.dirty_air == pytest.approx(0.7, abs=1e-6)


def test_a_car_faster_in_a_wake_is_not_rewarded_for_following():
    """A negative coefficient would have the simulation prefer to sit in traffic."""
    fit = fit_pace(in_traffic(-0.5), dirty_air=True)

    assert fit is not None
    assert fit.dirty_air == 0.0
    assert fit.n_traffic_laps == 0


def test_off_by_default_so_older_callers_fit_as_before():
    laps = in_traffic(0.8)
    fit = fit_pace(laps)

    assert fit.dirty_air == 0.0
    assert fit.n_traffic_laps == 0


def test_an_absurd_penalty_is_warned_about():
    fit = fit_pace(in_traffic(5.0), dirty_air=True)

    assert any("not aero" in w for w in fit.warnings)


def test_the_filter_can_keep_traffic_laps_for_it():
    laps = in_traffic(0.8)
    kept, _ = filter_laps(laps, CleanLapConfig(exclude_traffic=False))
    dropped, _ = filter_laps(laps)

    assert len(kept) > len(dropped)


def test_the_summary_says_what_traffic_cost():
    text = str(fit_pace(in_traffic(0.8), dirty_air=True))

    assert "dirty air" in text
    assert "+0.800" in text
