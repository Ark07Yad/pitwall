#!/usr/bin/env python3
"""Fit when rivals stop, from every dry car-lap since 2022.

    python scripts/fetch_stop_laps.py          # once: car-laps from the cache
    python scripts/fit_rival_stops.py

Writes the model the engine loads (`data/history/rival_stops.json`) and what it
was judged on (`reports/rival-stops.json`): the odds each condition multiplies a
stop by, with intervals from resampling races, and the predicted stop rate
against the observed one in the places a pit call turns on - before the first
stop late in a race, under a safety car, and on the lap after the car behind
pitted.

**Dry laps only.** A car on an intermediate stops when the track dries, which is
weather, not strategy; a race more than a tenth wet is left out whole, because
its slick stints were chosen around the rain. Lap 1 is left out: a stop at the
end of it is damage.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pitwall.models.rival_stops import (  # noqa: E402
    COVER_GAP,
    FEATURES,
    SLICKS,
    RivalStopModel,
    design,
    fit_logistic,
    left_bucket,
)
from pitwall.models.safety_car import normalise_circuit  # noqa: E402

MAX_WET_SHARE = 0.10
# Ridge weight on each circuit's offset, in units of car-laps' information:
# large enough that a circuit with two races sits near the field.
CIRCUIT_PENALTY = 30.0
SHARED_PENALTY = 0.1


def prepare(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame["race"] = frame.season.astype(str) + "-" + frame["round"].astype(str)
    wet = frame.groupby("race").compound.apply(lambda c: (~c.isin(SLICKS)).mean())
    dry = wet[wet <= MAX_WET_SHARE].index
    frame = frame[frame.race.isin(dry) & frame.compound.isin(SLICKS) & (frame.lap >= 2)]
    frame = frame[frame.lap < frame.total].copy()
    frame["c"] = frame.compound.map({c: i for i, c in enumerate(SLICKS)}).astype(int)
    frame["progress"] = frame.lap / frame.total
    frame["covering"] = frame.behind_pit.astype(bool) & (frame.gap_behind < COVER_GAP)
    frame["key"] = frame.circuit.map(normalise_circuit)
    frame["y"] = frame.pit.astype(bool).astype(float)
    return frame.reset_index(drop=True)


def matrix(frame: pd.DataFrame, circuits: list[str]) -> np.ndarray:
    shared = design(
        compound=frame.c.to_numpy(),
        age=frame.age.to_numpy(),
        stops=frame.stops.to_numpy(),
        progress=frame.progress.to_numpy(),
        safety_car=(frame.status == "sc").to_numpy(),
        vsc=(frame.status == "vsc").to_numpy(),
        covering=frame.covering.to_numpy(),
    )
    index = {c: i for i, c in enumerate(circuits)}
    dummies = np.zeros((len(frame), len(circuits)))
    dummies[np.arange(len(frame)), frame.key.map(index).to_numpy()] = 1.0
    return np.column_stack([*shared, dummies])


def fit(frame: pd.DataFrame, circuits: list[str]) -> np.ndarray:
    x = matrix(frame, circuits)
    penalty = np.r_[np.full(len(FEATURES), SHARED_PENALTY), np.full(len(circuits), CIRCUIT_PENALTY)]
    return fit_logistic(x, frame.y.to_numpy(), penalty=penalty)


def compound_choice(frame: pd.DataFrame) -> dict[tuple[int, int, int], int]:
    """Most common compound taken at a stop, by tyre, stint and laps left."""
    nxt = frame.sort_values(["race", "driver", "lap"]).copy()
    nxt["next_c"] = nxt.groupby(["race", "driver"]).c.shift(-1)
    stops = nxt[nxt.y == 1].dropna(subset=["next_c"])
    stops = stops.assign(
        first=(stops.stops == 0).astype(int),
        bucket=left_bucket((stops.total - stops.lap).to_numpy()),
    )
    choice: dict[tuple[int, int, int], int] = {}
    for (c, f, b), group in stops.groupby(["c", "first", "bucket"]):
        choice[(int(c), int(f), int(b))] = int(group.next_c.mode().iloc[0])
    return choice


def check(frame: pd.DataFrame, p: np.ndarray) -> list[dict[str, object]]:
    """Predicted against observed stops where it matters."""
    late_first = (frame.stops == 0) & (frame.progress > 0.6)
    cuts = {
        "all dry laps": np.ones(len(frame), dtype=bool),
        "green": (frame.status == "green").to_numpy(),
        "safety car": (frame.status == "sc").to_numpy(),
        "safety car, not yet stopped": ((frame.status == "sc") & (frame.stops == 0)).to_numpy(),
        "VSC": (frame.status == "vsc").to_numpy(),
        "not yet stopped, past 60%": late_first.to_numpy(),
        "stopped once, green": ((frame.stops == 1) & (frame.status == "green")).to_numpy(),
        "car behind just pitted, close": frame.covering.to_numpy(),
    }
    for decile in range(10):
        lo, hi = decile / 10, (decile + 1) / 10
        cuts[f"race {lo:.0%}-{hi:.0%}"] = (
            (frame.progress > lo) & (frame.progress <= hi)
        ).to_numpy()
    return [
        {
            "cut": name,
            "car_laps": int(mask.sum()),
            "observed": int(frame.y[mask].sum()),
            "predicted": round(float(p[mask].sum()), 1),
        }
        for name, mask in cuts.items()
    ]


def stops_per_car(frame: pd.DataFrame, p: np.ndarray) -> tuple[float, float]:
    """Mean stops per car per race, observed and implied."""
    cars = frame.groupby(["race", "driver"]).ngroups
    return float(frame.y.sum() / cars), float(p.sum() / cars)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--laps", type=Path, default=Path("data/raw/stop_laps.csv.gz"))
    parser.add_argument("--out", type=Path, default=Path("data/history/rival_stops.json"))
    parser.add_argument("--report", type=Path, default=Path("reports/rival-stops.json"))
    parser.add_argument("--resamples", type=int, default=100)
    parser.add_argument("--until", type=int, help="fit on seasons up to and including this one")
    args = parser.parse_args()

    laps = pd.read_csv(args.laps)
    if args.until:
        laps = laps[laps.season <= args.until]
    frame = prepare(laps)
    circuits = sorted(frame.key.unique())
    beta = fit(frame, circuits)
    n = len(FEATURES)
    model = RivalStopModel(
        coefficients=dict(zip(FEATURES, (float(b) for b in beta[:n]), strict=True)),
        circuit_offset={c: round(float(b), 4) for c, b in zip(circuits, beta[n:], strict=True)},
        next_choice=compound_choice(frame),
        n_races=int(frame.race.nunique()),
        n_car_laps=len(frame),
        n_stops=int(frame.y.sum()),
    )
    x = matrix(frame, circuits)
    p = 1.0 / (1.0 + np.exp(-(x @ beta)))

    # Intervals on the odds ratios: refit on races drawn with replacement.
    rng = np.random.default_rng(0)
    races = frame.race.unique()
    by_race = {r: g for r, g in frame.groupby("race")}
    draws = []
    for _ in range(args.resamples):
        sample = pd.concat([by_race[r] for r in rng.choice(races, len(races))], ignore_index=True)
        draws.append(fit(sample, circuits)[:n])
    draws = np.array(draws)
    odds = {
        name: {
            "odds": round(float(np.exp(beta[i])), 2),
            "ci": [round(float(np.exp(q)), 2) for q in np.percentile(draws[:, i], [2.5, 97.5])],
        }
        for i, name in enumerate(FEATURES)
        if name in ("safety_car", "vsc", "covering")
    }
    sc, sc_first_term = FEATURES.index("safety_car"), FEATURES.index("safety_car_first")
    sc_first = beta[sc] + beta[sc_first_term]
    sc_first_draws = draws[:, sc] + draws[:, sc_first_term]
    odds["safety_car, not yet stopped"] = {
        "odds": round(float(np.exp(sc_first)), 2),
        "ci": [round(float(np.exp(q)), 2) for q in np.percentile(sc_first_draws, [2.5, 97.5])],
    }

    observed, implied = stops_per_car(frame, p)
    report = {
        "races": model.n_races,
        "car_laps": model.n_car_laps,
        "stops": model.n_stops,
        "stops_per_car": {"observed": round(observed, 3), "implied": round(implied, 3)},
        "odds": odds,
        "calibration": check(frame, p),
        "circuit_offset": model.circuit_offset,
    }
    args.out.write_text(json.dumps(model.to_json(), indent=1) + "\n", encoding="utf-8")
    args.report.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")

    print(model)
    print(f"stops per car: observed {observed:.2f}, implied {implied:.2f}")
    for name, value in odds.items():
        print(f"  {name:<28} x{value['odds']:<5} [{value['ci'][0]}, {value['ci'][1]}]")
    print(f"\n  {'cut':<32} {'car-laps':>8} {'observed':>8} {'predicted':>9}")
    for row in report["calibration"]:
        print(f"  {row['cut']:<32} {row['car_laps']:>8} {row['observed']:>8} {row['predicted']:>9}")
    print(f"\n-> {args.out}, {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
