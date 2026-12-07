#!/usr/bin/env python3
"""The 2026 season, replayed through one version of the engine.

The live ledger cannot say whether the engine is getting better. Its rows were
written by a dozen versions of it, at whichever laps each one happened to speak
on, for whichever races the Mac stayed awake through; a change in its numbers is
as likely to be a change in the races as in the engine. This holds the races
still and lets the engine vary:

    python scripts/season_benchmark.py --label engine
    python scripts/season_benchmark.py --label noise-0.5 --set lap_noise=0.5
    python scripts/season_benchmark.py --compare engine noise-0.5

The configuration is the one the engine ships: measured dynamics, the measured
pace error (`PACE_ERROR_SD`) and the fitted rival stops. `--no-rivals` and
`--set pace_sd=0` take each back to the engine as it was on the morning of 7
December 2026; `--rivals MODEL` swaps in another fit, such as one that leaves
the season being scored out of it.

Every complete 2026 race recording on this machine - seventeen circuits, one
recording each - is folded once, and on every `--every`th lap where the engine
would speak, the whole field is forecast exactly as the live engine forecasts
it: same pace fit, same models, same simulation. Every third car is also given
a pit call, graded as `stop_calls.py` grades them.

**The rows stay with the recordings.** They name drivers and finishing
positions, which are F1's data; they go to `data/raw/benchmark/`. What is
committed is the summary in `reports/season-benchmark/`, one file per label.

**Compared by race, not by row.** The cars of one race share its afternoon -
its safety cars, its strategy - so their errors are not independent, and a
difference that comes from one race is not a finding. `--compare` reports each
metric's difference with an interval from resampling races, and how many races
moved each way.

**The median, beside the mean.** A forecast's expected position is a mean, and
absolute error rewards a median: a car with even odds of P3 or P9 has a mean of
6, a position it was never going to finish in. Both are scored.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

# One recording per circuit, complete from lap 2 to the flag. Austin and Lusail
# are left out: the Mac slept through most of both.
SEASON = [
    "2026-r3-archive.txt",  # Suzuka
    "2026-r5-archive.txt",  # Montreal
    "2026-r6-archive.txt",  # Monte Carlo
    "2026-r7-archive.txt",  # Catalunya
    "2026-r9-archive.txt",  # Silverstone
    "2026-r10-archive.txt",  # Spa-Francorchamps
    "2026-hungary-archive.txt",  # Hungaroring
    "2026-netherlands-archive.txt",  # Zandvoort
    "2026-italy-race.txt",  # Monza
    "2026-r14-archive.txt",  # Madring
    "2026-baku-race.txt",  # Baku
    "2026-r16-race.txt",  # Kuala Lumpur
    "2026-singapore-archive.txt",  # Singapore
    "2026-mexico-city-race.txt",  # Mexico City
    "2026-sao-paulo-race.txt",  # Interlagos
    "2026-las-vegas-race.txt",  # Las Vegas
    "2026-yas-marina-race.txt",  # Yas Marina
]
RAW = Path("data/raw")
ROWS = RAW / "benchmark"
REPORTS = Path("reports/season-benchmark")
CALL_EVERY_NTH_CAR = 3


def _parse_overrides(pairs: list[str]) -> dict[str, Any]:
    from pitwall.sim import SimConfig

    fields = {f.name: f.type for f in dataclasses.fields(SimConfig)}
    out: dict[str, Any] = {}
    for pair in pairs:
        name, _, value = pair.partition("=")
        if name not in fields:
            raise SystemExit(f"--set {pair}: SimConfig has no field {name!r}")
        kind = fields[name]
        out[name] = (
            int(value)
            if kind in (int, "int")
            else value == "true"
            if kind in (bool, "bool")
            else float(value)
        )
    return out


def replay(job: tuple[str, int, int, dict[str, Any], bool, str | None]) -> list[dict[str, Any]]:
    """Every forecast and call for one recording, made as the live engine makes them."""
    name, every, sims, overrides, dirty_air, rival_path = job
    from pitwall.feed.replay import read_events
    from pitwall.laps import CleanLapConfig, LapCollector, filter_laps, stop_laps
    from pitwall.ledger.log import prediction_from
    from pitwall.models import (
        EventKind,
        fit_attrition,
        fit_degradation,
        fit_hazard,
        fit_neutralisation,
        fit_overtaking,
        fit_pace,
        fit_pit_loss,
        load_degradation,
        load_history,
        load_overtaking,
        load_pit_loss,
        load_rival_stops,
        load_stops,
        neutralisation_index,
    )
    from pitwall.sim import (
        PACE_ERROR_SD,
        SimConfig,
        entries_from_state,
        evaluate_actions,
        simulate,
        tuned,
    )

    history = load_history("data/history/safety_car.json")
    hazard = fit_hazard(history, kind=EventKind.ANY)
    attrition = fit_attrition(history)
    pit_loss = fit_pit_loss(load_pit_loss("data/history/pit_loss.json"))
    prior = fit_degradation(
        load_degradation("data/history/degradation.json"), history=neutralisation_index(history)
    )
    overtaking = fit_overtaking(load_overtaking("data/history/overtaking.json"))
    neutralisation = fit_neutralisation(load_stops("data/history/neutralised_stops.json"), history)
    lap_filter = CleanLapConfig(exclude_traffic=not dirty_air)
    rivals = load_rival_stops(rival_path) if rival_path else None

    path = RAW / name
    collector = LapCollector()
    states: list[tuple[int, Any, Any]] = []
    seen = 0
    rows: list[dict[str, Any]] = []
    for event in read_events(path):
        collector.apply(event)
        state = collector.state
        if state.lap <= seen:
            continue
        seen = state.lap
        if state.lap < 2 or state.lap % every or not state.total_laps:
            continue
        # The moment the lap counter turns over is the moment the live engine
        # decides, and from the same state: nothing later has been read.
        clean, _ = filter_laps(collector.laps, lap_filter)
        pace = fit_pace(
            clean,
            prior=prior,
            circuit=state.circuit,
            total_laps=state.total_laps,
            dirty_air=dirty_air,
        )
        if pace is None or not pace.usable:
            continue
        entries = entries_from_state(state, pace)
        if not entries:
            continue
        config = dataclasses.replace(
            tuned(
                SimConfig(n_sims=sims),
                state.circuit,
                overtaking=overtaking,
                neutralisation=neutralisation,
                pace_error=PACE_ERROR_SD,
            ),
            **overrides,
        )
        states.append((state.lap, entries, (pace, config, state.circuit, state.total_laps)))

    finish = {c.number: c.position for c in collector.state.running_order() if c.position}
    stops = stop_laps(collector.laps)
    for lap, entries, (pace, config, circuit, total) in states:
        result = simulate(
            entries,
            from_lap=lap,
            total_laps=total,
            circuit=circuit,
            pace=pace,
            hazard=hazard,
            attrition=attrition,
            pit_loss=pit_loss,
            config=config,
            rivals=rivals,
        )
        held = {e.driver: i + 1 for i, e in enumerate(sorted(entries, key=lambda e: e.elapsed))}
        for index, driver in enumerate(result.drivers):
            column = result.positions[:, index]
            rows.append(
                {
                    "kind": "forecast",
                    "race": name,
                    "circuit": circuit,
                    "lap": lap,
                    "total_laps": total,
                    "driver": driver,
                    "position": held.get(driver, 0),
                    "expected_position": float(column.mean()),
                    "median_position": float(_median(column)),
                    "p_win": float((column == 1).mean()),
                    "p_top3": float((column <= 3).mean()),
                    "p_points": float((column <= 10).mean()),
                    "final": finish.get(driver),
                }
            )
        ranked = sorted(entries, key=lambda e: held.get(e.driver, 99))
        for entry in ranked[::CALL_EVERY_NTH_CAR]:
            rec = evaluate_actions(
                entries,
                our_driver=entry.driver,
                from_lap=lap,
                total_laps=total,
                circuit=circuit,
                pace=pace,
                hazard=hazard,
                attrition=attrition,
                pit_loss=pit_loss,
                config=config,
                rivals=rivals,
            )
            row = dataclasses.asdict(
                prediction_from(rec, session=name, circuit=circuit, total_laps=total)
            )
            row.update(
                kind="call",
                race=name,
                final=finish.get(entry.driver),
                stops=stops.get(entry.driver, []),
            )
            rows.append(row)
    print(f"  {name:<30} {len(states):>3} decision laps", file=sys.stderr, flush=True)
    return rows


def _median(column: Any) -> float:
    import numpy as np

    return float(np.median(column))


def _brier(pairs: list[tuple[float, float]]) -> float:
    return sum((p - o) ** 2 for p, o in pairs) / len(pairs) if pairs else 0.0


def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Forecasts and calls, over the season and per race."""
    from pitwall.ledger.score import decisive_on_timing, stop_agreement

    def forecast_block(own: list[dict[str, Any]]) -> dict[str, Any]:
        own = [r for r in own if r["final"]]
        if not own:
            return {}
        held = [r for r in own if r["position"]]
        return {
            "n": len(own),
            "brier_win": _brier([(r["p_win"], r["final"] == 1) for r in own]),
            "brier_top3": _brier([(r["p_top3"], r["final"] <= 3) for r in own]),
            "brier_points": _brier([(r["p_points"], r["final"] <= 10) for r in own]),
            "baseline_win": _brier([(r["position"] == 1, r["final"] == 1) for r in held]),
            "baseline_top3": _brier([(r["position"] <= 3, r["final"] <= 3) for r in held]),
            "baseline_points": _brier([(r["position"] <= 10, r["final"] <= 10) for r in held]),
            "error_mean": sum(abs(r["expected_position"] - r["final"]) for r in own) / len(own),
            "error_median": sum(abs(r["median_position"] - r["final"]) for r in own) / len(own),
            "error_baseline": sum(abs(r["position"] - r["final"]) for r in held) / len(held),
        }

    def call_block(own: list[dict[str, Any]]) -> dict[str, Any]:
        said = followed = decisive = did = 0
        for r in own:
            s, d = stop_agreement(r, [int(x) for x in r["stops"]])
            if decisive_on_timing(r):
                decisive += 1
                did += d
                if s:
                    said += 1
                    followed += d
        return {
            "calls": len(own),
            "decisive": decisive,
            "stop_soon": said,
            "followed": followed,
            "base_rate": did / decisive if decisive else 0.0,
        }

    forecasts = [r for r in rows if r["kind"] == "forecast"]
    calls = [r for r in rows if r["kind"] == "call"]
    races = sorted({r["race"] for r in rows})
    return {
        "season": {**forecast_block(forecasts), **call_block(calls)},
        "races": {
            race: {
                "circuit": next(r["circuit"] for r in rows if r["race"] == race),
                "laps": sorted({r["lap"] for r in forecasts if r["race"] == race}),
                **forecast_block([r for r in forecasts if r["race"] == race]),
                **call_block([r for r in calls if r["race"] == race]),
            }
            for race in races
        },
    }


def compare(base: dict[str, Any], other: dict[str, Any]) -> str:
    """Per-race differences, with an interval from resampling races."""
    metrics = ("brier_win", "brier_top3", "brier_points", "error_mean", "error_median")
    races = sorted(set(base["races"]) & set(other["races"]))
    rng = random.Random(1)
    lines = [f"{len(races)} races in both", ""]
    lines.append(
        f"  {'metric':<14}{'base':>9}{'other':>9}{'change':>9}   95% CI          better in"
    )
    for metric in metrics:
        diffs = {
            r: (other["races"][r][metric] - base["races"][r][metric], base["races"][r]["n"])
            for r in races
            if metric in base["races"][r] and metric in other["races"][r]
        }

        def weighted(sample: list[str], diffs: dict = diffs) -> float:
            total = sum(diffs[r][1] for r in sample)
            return sum(diffs[r][0] * diffs[r][1] for r in sample) / total

        names = list(diffs)
        boots = sorted(weighted([rng.choice(names) for _ in names]) for _ in range(4000))
        better = sum(1 for d, _ in diffs.values() if d < 0)
        lines.append(
            f"  {metric:<14}{base['season'][metric]:>9.4f}{other['season'][metric]:>9.4f}"
            f"{weighted(names):>+9.4f}   [{boots[100]:+.4f}, {boots[3899]:+.4f}]"
            f"   {better}/{len(names)}"
        )
    for key in ("stop_soon", "followed"):
        lines.append(f"  {key:<14}{base['season'][key]:>9}{other['season'][key]:>9}")
    lines.append("")
    lines.append("  lower is better throughout; the change is other minus base, weighted by cars")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", help="name of this run")
    parser.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE")
    parser.add_argument("--every", type=int, default=2, help="forecast every Nth lap")
    parser.add_argument("--sims", type=int, default=1500)
    parser.add_argument("--no-dirty-air", action="store_true")
    parser.add_argument(
        "--rivals",
        default="data/history/rival_stops.json",
        metavar="MODEL",
        help="the fitted rival stop model every other car stops by",
    )
    parser.add_argument(
        "--no-rivals", action="store_true", help="no car but the one being advised stops"
    )
    parser.add_argument("--races", default="", help="comma-separated recordings, default all")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--compare", nargs=2, metavar=("BASE", "OTHER"))
    args = parser.parse_args()

    if args.compare:
        base, other = (
            json.loads((REPORTS / f"{label}.json").read_text()) for label in args.compare
        )
        print(compare(base, other))
        return 0
    if not args.label:
        parser.error("give --label for a run, or --compare BASE OTHER")

    overrides = _parse_overrides(args.set)
    if args.no_rivals:
        args.rivals = None
    wanted = [r.strip() for r in args.races.split(",") if r.strip()] or SEASON
    present = [name for name in wanted if (RAW / name).exists()]
    for name in sorted(set(wanted) - set(present)):
        print(f"  {name}: not on this machine, skipped", file=sys.stderr)
    jobs = [
        (name, args.every, args.sims, overrides, not args.no_dirty_air, args.rivals)
        for name in present
    ]
    rows: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for own in pool.map(replay, jobs):
            rows.extend(own)

    ROWS.mkdir(parents=True, exist_ok=True)
    (ROWS / f"{args.label}.jsonl").write_text(
        "\n".join(json.dumps(r, default=str) for r in rows) + "\n", encoding="utf-8"
    )
    summary = {
        "label": args.label,
        "overrides": overrides,
        "every": args.every,
        "sims": args.sims,
        "dirty_air": not args.no_dirty_air,
        "rivals": args.rivals,
        **score(rows),
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"{args.label}.json").write_text(json.dumps(summary, indent=1) + "\n")
    season = summary["season"]
    print(
        f"{args.label}: {season['n']:,} forecasts, {len(summary['races'])} races\n"
        f"  Brier win {season['brier_win']:.4f} (order holds {season['baseline_win']:.4f})  "
        f"top 3 {season['brier_top3']:.4f} ({season['baseline_top3']:.4f})  "
        f"points {season['brier_points']:.4f} ({season['baseline_points']:.4f})\n"
        f"  position error: mean {season['error_mean']:.2f}, median {season['error_median']:.2f}, "
        f"order holds {season['error_baseline']:.2f}\n"
        f"  stop soon {season['stop_soon']} of {season['decisive']} decisive calls, "
        f"{season['followed']} followed; base rate {season['base_rate']:.0%}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
