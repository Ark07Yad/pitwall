#!/usr/bin/env python3
"""How wrong is a car's fitted pace, and how noisy is a lap, in races already run?

The simulation moves cars about the order with one source of chance: every lap,
every car gets an independent `lap_noise` (0.7 s, set by hand) added to the pace
the fit gave it. The fitted pace itself it takes as exact. Over the 2026 season
that engine forecast finishing positions *worse* than "the order holds" in every
live race, and this asks why, in two measurements on the same recordings:

    python scripts/measure_pace_noise.py data/raw/2026-*-archive.txt ...

**Lap-to-lap noise.** Residuals around the end-of-race fit, each driver's stint
mean taken out so persistent differences do not count as noise. Their spread,
and how much one lap's residual carries into the next. The simulation's noise
is independent from lap to lap; real noise is not, and what matters to a
finishing position is how it adds up, which for a lag-one correlation `r` is
`sd * sqrt((1 + r) / (1 - r))` a lap.

**Persistent pace error.** At every fourth lap the engine could speak on, the
fit made then is held against each car's next ten laps: the mean of
(actual - predicted) is how far off that car's pace was. Taken relative to the
field on the same lap - an error every car shares moves nobody - and with the
lap noise's share of a ten-lap mean subtracted, what is left is the error the
simulation does not know it has.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

AHEAD = 10
EVERY = 4
OUTLIER = 3.0


def measure(path: str) -> dict[str, Any]:
    from pitwall.feed.replay import read_events
    from pitwall.laps import CleanLapConfig, LapCollector, filter_laps
    from pitwall.models import (
        fit_degradation,
        fit_pace,
        load_degradation,
        load_history,
        neutralisation_index,
    )
    from pitwall.models.pace import dirty_air_exposure

    history = load_history("data/history/safety_car.json")
    prior = fit_degradation(
        load_degradation("data/history/degradation.json"), history=neutralisation_index(history)
    )
    lap_filter = CleanLapConfig(exclude_traffic=False)

    def predict(fit: Any, lap: Any) -> float:
        return (
            fit.driver_pace[lap.driver]
            + fit.race_lap_coef * lap.lap
            + fit.compound_offset.get(lap.compound, 0.0)
            + fit.degradation_at(lap.compound, lap.tyre_age)
            + fit.dirty_air * dirty_air_exposure(lap.interval)
        )

    collector = LapCollector()
    fits: dict[int, Any] = {}
    seen = 0
    for event in read_events(Path(path)):
        collector.apply(event)
        state = collector.state
        if state.lap <= seen:
            continue
        seen = state.lap
        if state.lap % EVERY:
            continue
        clean, _ = filter_laps(collector.laps, lap_filter)
        fit = fit_pace(
            clean,
            prior=prior,
            circuit=state.circuit,
            total_laps=state.total_laps,
            dirty_air=True,
        )
        if fit is not None and fit.usable:
            fits[state.lap] = fit

    clean, _ = filter_laps(collector.laps, lap_filter)
    state = collector.state
    end = fit_pace(
        clean, prior=prior, circuit=state.circuit, total_laps=state.total_laps, dirty_air=True
    )
    out: dict[str, Any] = {"race": Path(path).name, "circuit": state.circuit}
    if end is None or not end.usable:
        out["skipped"] = "no usable end-of-race fit"
        return out

    stints: dict[tuple, list[tuple[int, float]]] = defaultdict(list)
    for lap in sorted(clean, key=lambda x: (x.driver, x.lap)):
        if lap.driver in end.driver_pace and lap.compound in end.degradation:
            stints[(lap.driver, lap.stint)].append((lap.lap, lap.lap_time - predict(end, lap)))
    residuals: list[float] = []
    pairs: list[tuple[float, float]] = []
    for run in stints.values():
        if len(run) < 5:
            continue
        values = np.array([v for _, v in run])
        values -= values.mean()
        keep = np.abs(values) < OUTLIER
        residuals += list(values[keep])
        numbers = [n for n, _ in run]
        pairs += [
            (values[i], values[i + 1])
            for i in range(len(values) - 1)
            if numbers[i + 1] == numbers[i] + 1 and keep[i] and keep[i + 1]
        ]
    sd = float(np.std(residuals))
    lag = float(np.corrcoef(np.array(pairs).T)[0, 1]) if len(pairs) > 10 else 0.0

    errors: list[float] = []
    counts: list[int] = []
    for at, fit in fits.items():
        own: list[tuple[float, int]] = []
        for driver in fit.driver_pace:
            ahead = [
                lap.lap_time - predict(fit, lap)
                for lap in clean
                if lap.driver == driver
                and at <= lap.lap < at + AHEAD
                and lap.compound in fit.degradation
            ]
            ahead = [x for x in ahead if abs(x) < OUTLIER]
            if len(ahead) >= AHEAD // 2 + 1:
                own.append((float(np.mean(ahead)), len(ahead)))
        if len(own) < 6:
            continue
        field = float(np.mean([m for m, _ in own]))
        errors += [m - field for m, _ in own]
        counts += [n for _, n in own]

    out.update(
        laps=len(residuals),
        lap_sd=sd,
        lag1=lag,
        long_run_sd=sd * float(np.sqrt((1 + lag) / (1 - lag))) if lag < 1 else float("nan"),
        decision_laps=len(fits),
        cars=len(errors),
    )
    if errors:
        mean_n = float(np.mean(counts))
        # What a ten-lap mean of correlated noise contributes on its own.
        noise_share = out["long_run_sd"] ** 2 / mean_n
        out["pace_error_sd_raw"] = float(np.std(errors))
        out["pace_error_sd"] = float(np.sqrt(max(0.0, np.var(errors) - noise_share)))
        out["errors"] = errors
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recordings", nargs="+")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--out", type=Path, default=Path("reports/pace-noise.json"))
    args = parser.parse_args()

    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(measure, args.recordings))

    print(
        f"  {'race':<30}{'laps':>6}{'lap sd':>8}{'lag 1':>7}{'long-run':>10}"
        f"{'cars':>6}{'pace error':>12}"
    )
    for r in results:
        if "skipped" in r:
            print(f"  {r['race']:<30}  {r['skipped']}")
            continue
        print(
            f"  {r['race']:<30}{r['laps']:>6}{r['lap_sd']:>8.3f}{r['lag1']:>+7.2f}"
            f"{r['long_run_sd']:>10.3f}{r['cars']:>6}"
            f"{r.get('pace_error_sd', float('nan')):>12.3f}"
        )
    used = [r for r in results if "pace_error_sd" in r]
    pooled = [e for r in used for e in r["errors"]]
    lap_sd = float(np.median([r["lap_sd"] for r in used]))
    lag = float(np.median([r["lag1"] for r in used]))
    long_run = float(np.median([r["long_run_sd"] for r in used]))
    pace_sd = float(np.median([r["pace_error_sd"] for r in used]))
    print(
        f"\n  median over {len(used)} races: lap sd {lap_sd:.3f}, lag 1 {lag:+.2f}, "
        f"long-run {long_run:.3f} s/lap (simulation: 0.7, independent)\n"
        f"  persistent pace error, relative to the field: {pace_sd:.3f} s/lap "
        f"(simulation: none); pooled raw sd {np.std(pooled):.3f} over {len(pooled)} car-windows"
    )
    summary = {
        "median": {
            "lap_sd": lap_sd,
            "lag1": lag,
            "long_run_sd": long_run,
            "pace_error_sd": pace_sd,
        },
        "races": [{k: v for k, v in r.items() if k != "errors"} for r in results],
    }
    args.out.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
