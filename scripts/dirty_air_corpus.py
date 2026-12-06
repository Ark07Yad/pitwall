#!/usr/bin/env python3
"""Does fitting dirty air, rather than filtering it, make better calls?

Until December 2026 every lap run within 2 s of the car ahead was dropped
before the pace fit. Measured against fits on the laps that were kept, the loss
lives inside a second (see `DIRTY_AIR_RANGE`), so most of what was dropped was
clean air, and the rest could be described rather than discarded.

This asks the question the way `dynamics_corpus.py` does: each recording is
folded at fixed fractions of the race, and every other car is advised twice
from that one state - once with traffic filtered (A, the old engine) and once
with traffic kept and the term fitted (C). Nothing else differs, including the
simulation's seed.

    python scripts/dirty_air_corpus.py --rows rows.jsonl data/raw/2026-*-race.txt ...
    python scripts/dirty_air_corpus.py --score rows.jsonl

The rows name drivers and finishing positions, so they stay with the
recordings; `--score` writes the summary, which is what is committed.

**Graded two ways.** The forecasts - top three, points, finishing position -
against the classification, resampled by race for an interval, because the
cars of one race share its errors. And the decisive "stop within three laps"
calls against whether the car did, as `stop_calls.py` grades them.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

VARIANTS = ("A", "C")


def run(recordings: list[Path], rows_out: Path, sims: int) -> None:
    from pitwall.laps import CleanLapConfig, filter_laps, fold_to_lap, stop_laps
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
        load_stops,
        neutralisation_index,
    )
    from pitwall.sim import SimConfig, entries_from_state, evaluate_actions, tuned

    history = load_history("data/history/safety_car.json")
    hazard = fit_hazard(history, kind=EventKind.ANY)
    attrition = fit_attrition(history)
    pit_loss = fit_pit_loss(load_pit_loss("data/history/pit_loss.json"))
    prior = fit_degradation(
        load_degradation("data/history/degradation.json"), history=neutralisation_index(history)
    )
    overtaking = fit_overtaking(load_overtaking("data/history/overtaking.json"))
    neutralisation = fit_neutralisation(load_stops("data/history/neutralised_stops.json"), history)
    variants = {
        "A": (CleanLapConfig(), False),
        "C": (CleanLapConfig(exclude_traffic=False), True),
    }

    rows: list[dict[str, Any]] = []
    for recording in recordings:
        end = fold_to_lap(recording, 10**9)
        total = end.state.total_laps
        stops = stop_laps(end.laps)
        final = {c.number: c.position for c in end.state.running_order() if c.position}
        for fraction in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
            lap = max(1, int(total * fraction))
            collector = fold_to_lap(recording, lap)
            state = collector.state
            fits = {}
            for name, (config, air) in variants.items():
                clean, _ = filter_laps(collector.laps, config)
                fits[name] = fit_pace(
                    clean, prior=prior, circuit=state.circuit, total_laps=total, dirty_air=air
                )
            usable = {name: bool(fit and fit.usable) for name, fit in fits.items()}
            print(f"{recording.name:<28} lap {lap:>2}/{total} usable {usable}", flush=True)
            if not all(usable.values()):
                rows.append({"race": recording.name, "lap": lap, "usable": usable})
                continue
            config = tuned(
                SimConfig(n_sims=sims),
                state.circuit,
                overtaking=overtaking,
                neutralisation=neutralisation,
            )
            order = {c.number: c.position for c in state.running_order() if c.position}
            for name, pace in fits.items():
                entries = entries_from_state(state, pace)
                for entry in sorted(entries, key=lambda e: order.get(e.driver, 99))[::2]:
                    rec = evaluate_actions(
                        entries,
                        our_driver=entry.driver,
                        from_lap=lap,
                        total_laps=total,
                        circuit=state.circuit,
                        pace=pace,
                        hazard=hazard,
                        attrition=attrition,
                        pit_loss=pit_loss,
                        config=config,
                    )
                    row = dataclasses.asdict(
                        prediction_from(rec, session="x", circuit=state.circuit, total_laps=total)
                    )
                    row.update(
                        variant=name,
                        race=recording.name,
                        final=final.get(entry.driver),
                        stops=stops.get(entry.driver, []),
                        air=pace.dirty_air,
                    )
                    rows.append(row)
        rows_out.write_text("\n".join(json.dumps(r, default=str) for r in rows) + "\n")


def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    from pitwall.ledger.score import decisive_on_timing, stop_agreement

    calls = [r for r in rows if "variant" in r]
    skipped = [r for r in rows if "usable" in r]
    paired: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for r in calls:
        if r["final"]:
            paired[(r["race"], r["lap"], r["tla"])][r["variant"]] = r
    pairs = [v for v in paired.values() if len(v) == 2]

    def label(r: dict) -> str:
        how = "stay" if not r["stop"] else f"pit+{int(r['pit_lap']) - int(r['lap'])}"
        return f"{how}/{r['compound']}"

    summary: dict[str, Any] = {
        "decision_points": len({(r["race"], r["lap"]) for r in calls}),
        "only_measured_usable": sum(
            1 for r in skipped if r["usable"]["C"] and not r["usable"]["A"]
        ),
        "only_filtered_usable": sum(
            1 for r in skipped if r["usable"]["A"] and not r["usable"]["C"]
        ),
        "neither_usable": sum(1 for r in skipped if not any(r["usable"].values())),
        "cars": len(pairs),
        "calls_changed": sum(1 for v in pairs if label(v["A"]) != label(v["C"])),
        "variants": {},
    }
    for name in VARIANTS:
        own = [v[name] for v in pairs]
        said = followed = decisive = decisive_did = 0
        for r in own:
            s, d = stop_agreement(r, [int(x) for x in r["stops"]])
            if decisive_on_timing(r):
                decisive += 1
                decisive_did += d
                if s:
                    said += 1
                    followed += d
        summary["variants"][name] = {
            "stop_soon": said,
            "followed": followed,
            "base_rate": [decisive_did, decisive],
            "position_error": sum(abs(r["expected_position"] - r["final"]) for r in own) / len(own),
            "brier_top3": sum((r["p_top3"] - (r["final"] <= 3)) ** 2 for r in own) / len(own),
            "brier_points": sum((r["p_points"] - (r["final"] <= 10)) ** 2 for r in own) / len(own),
        }

    # Filtered minus measured, per car, grouped by race for the resampling.
    per_race: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for (race, _, _), v in paired.items():
        if len(v) < 2:
            continue
        a, c, f = v["A"], v["C"], v["A"]["final"]
        per_race[race].append(
            (
                (a["p_top3"] - (f <= 3)) ** 2 - (c["p_top3"] - (f <= 3)) ** 2,
                (a["p_points"] - (f <= 10)) ** 2 - (c["p_points"] - (f <= 10)) ** 2,
                abs(a["expected_position"] - f) - abs(c["expected_position"] - f),
            )
        )
    races = sorted(per_race)
    rng = random.Random(1)
    gains = {}
    for i, metric in enumerate(("brier_top3", "brier_points", "position_error")):

        def mean(sample: list[str], i: int = i) -> float:
            xs = [x[i] for race in sample for x in per_race[race]]
            return sum(xs) / len(xs)

        boots = sorted(mean([rng.choice(races) for _ in races]) for _ in range(4000))
        gains[metric] = {
            "filtered_minus_measured": mean(races),
            "ci95": [boots[100], boots[3899]],
            "measured_better_in": sum(1 for r in races if sum(x[i] for x in per_race[r]) > 0),
            "races": len(races),
        }
    summary["gain"] = gains
    summary["dirty_air_by_race"] = {
        race: sorted(
            {round(r["air"], 2) for r in calls if r["race"] == race and r["variant"] == "C"}
        )
        for race in races
    }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recordings", nargs="*", type=Path)
    parser.add_argument("--rows", type=Path, help="run the comparison, writing every call here")
    parser.add_argument("--score", type=Path, help="score rows written by an earlier run")
    parser.add_argument("--sims", type=int, default=1200)
    parser.add_argument("--out", type=Path, default=Path("reports/dirty-air-corpus.json"))
    args = parser.parse_args()

    if args.rows:
        run(args.recordings, args.rows, args.sims)
    source = args.score or args.rows
    if source is None:
        parser.error("give --rows to run the comparison, or --score to score one")
    rows = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
    summary = score(rows)
    args.out.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    for name, v in summary["variants"].items():
        print(
            f"{name}: stop soon {v['stop_soon']}, followed {v['followed']}; "
            f"position error {v['position_error']:.2f}, Brier top 3 {v['brier_top3']:.4f}, "
            f"points {v['brier_points']:.4f}"
        )
    for metric, g in summary["gain"].items():
        lo, hi = g["ci95"]
        print(
            f"{metric}: filtered minus measured {g['filtered_minus_measured']:+.4f} "
            f"[{lo:+.4f}, {hi:+.4f}], measured better in {g['measured_better_in']}/{g['races']}"
        )
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
