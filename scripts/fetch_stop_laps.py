#!/usr/bin/env python3
"""Every car-lap of every cached race, with whether the car pitted at its end.

The material for measuring how rivals behave (`fit_rival_stops.py`): when cars
stop, how a safety car changes that, and whether a car responds to the car
beside it stopping. One row per car per lap:

    python scripts/fetch_stop_laps.py --from 2022 --to 2026

Each row carries the lap, the race distance, the tyre (compound and age), how
many stops the car has made before this lap, the track status, whether the car
pitted at the end of this lap, and - for the cars directly ahead and behind at
the end of the previous lap - the gap and whether that car pitted then.

**What counts as a stop.** A lap with a pit-in time, after which the car runs
again. A car that pits on its last lap is retiring, not stopping, and its lap is
dropped. Laps under a red flag are dropped: tyres are changed in the pit lane
without a stop, and nothing about the choice resembles a green-flag call.

The rows are F1's timing data, so they stay with the cache in `data/raw/`; what
is committed is the fitted model.
"""

from __future__ import annotations

import argparse
import logging
import sys
import warnings
from pathlib import Path
from typing import Any

warnings.filterwarnings("ignore")
logging.getLogger("fastf1").setLevel(logging.ERROR)

import fastf1  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_pit_loss import is_rate_limit  # noqa: E402

COLUMNS = [
    "season",
    "round",
    "circuit",
    "lap",
    "total",
    "driver",
    "compound",
    "age",
    "stops",
    "pit",
    "status",
    "gap_ahead",
    "ahead_pit",
    "gap_behind",
    "behind_pit",
]


def _seconds(value: Any) -> float:
    return float("nan") if pd.isna(value) else float(value.total_seconds())


def _status(codes: Any) -> str:
    text = "" if pd.isna(codes) else str(codes)
    if "5" in text:
        return "red"
    if "4" in text:
        return "sc"
    if "6" in text or "7" in text:
        return "vsc"
    return "green"


def rows_for(season: int, rnd: int) -> list[dict[str, Any]]:
    session = fastf1.get_session(season, rnd, "R")
    session.load(laps=True, telemetry=False, weather=False, messages=False)
    laps = session.laps
    if laps is None or laps.empty:
        return []
    try:
        circuit = str(session.session_info["Meeting"]["Circuit"]["ShortName"])
    except Exception:  # noqa: BLE001
        circuit = str(session.event["Location"])

    frame = pd.DataFrame(
        {
            "driver": laps.DriverNumber.astype(str),
            "lap": laps.LapNumber.astype(int),
            "time": [_seconds(t) for t in laps.Time],
            "compound": laps.Compound.astype(str).str.upper(),
            "age": pd.to_numeric(laps.TyreLife, errors="coerce"),
            "pit": laps.PitInTime.notna(),
            "status": [_status(s) for s in laps.TrackStatus],
        }
    ).sort_values(["driver", "lap"])
    total = int(frame.lap.max())

    # A pit-in on a car's final lap is a retirement, not a stop.
    last = frame.groupby("driver").lap.transform("max")
    frame = frame[~(frame.pit & (frame.lap == last))].copy()
    frame["stops"] = frame.groupby("driver").pit.transform(
        lambda s: s.astype(int).cumsum().shift(fill_value=0)
    )

    # Neighbours at the end of the previous lap: order by the time each car
    # crossed the line on that lap.
    ordered = frame.dropna(subset=["time"]).sort_values(["lap", "time"])
    ordered["ahead"] = ordered.groupby("lap").driver.shift(1)
    ordered["behind"] = ordered.groupby("lap").driver.shift(-1)
    ordered["gap_ahead"] = ordered.groupby("lap").time.diff()
    ordered["gap_behind"] = -ordered.groupby("lap").time.diff(-1)
    pitted = dict(zip(zip(ordered.driver, ordered.lap, strict=True), ordered.pit, strict=True))
    previous = ordered[["driver", "lap", "ahead", "behind", "gap_ahead", "gap_behind"]].copy()
    previous["ahead_pit"] = [
        bool(pitted.get((a, lap), False)) if isinstance(a, str) else False
        for a, lap in zip(previous.ahead, previous.lap, strict=True)
    ]
    previous["behind_pit"] = [
        bool(pitted.get((b, lap), False)) if isinstance(b, str) else False
        for b, lap in zip(previous.behind, previous.lap, strict=True)
    ]
    previous["lap"] += 1
    frame = frame.merge(
        previous[["driver", "lap", "gap_ahead", "ahead_pit", "gap_behind", "behind_pit"]],
        on=["driver", "lap"],
        how="left",
    )
    frame = frame[(frame.status != "red") & frame.age.notna()]
    frame["ahead_pit"] = frame.ahead_pit.fillna(False).astype(bool)
    frame["behind_pit"] = frame.behind_pit.fillna(False).astype(bool)
    frame["season"], frame["round"], frame["circuit"], frame["total"] = (
        season,
        rnd,
        circuit,
        total,
    )
    return frame[COLUMNS].to_dict("records")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", type=int, default=2022)
    parser.add_argument("--to", dest="end", type=int, default=2026)
    parser.add_argument("--out", type=Path, default=Path("data/raw/stop_laps.csv.gz"))
    parser.add_argument("--cache", default="cache")
    args = parser.parse_args()

    fastf1.Cache.enable_cache(args.cache)
    existing = pd.read_csv(args.out) if args.out.exists() else pd.DataFrame(columns=COLUMNS)
    done = set(zip(existing.season, existing["round"], strict=True))
    rows: list[dict[str, Any]] = existing.to_dict("records")

    def save() -> None:
        pd.DataFrame(rows, columns=COLUMNS).to_csv(args.out, index=False)

    for year in range(args.start, args.end + 1):
        try:
            schedule = fastf1.get_event_schedule(year, include_testing=False)
        except Exception as exc:  # noqa: BLE001
            print(f"{year}: could not load schedule ({type(exc).__name__})")
            continue
        for _, event in schedule.iterrows():
            rnd = int(event["RoundNumber"])
            if (year, rnd) in done:
                continue
            try:
                new = rows_for(year, rnd)
            except Exception as exc:  # noqa: BLE001
                if is_rate_limit(exc):
                    print("rate limited - re-run in an hour, progress is saved")
                    save()
                    return 0
                print(f"{year} r{rnd:<2} skipped ({type(exc).__name__}: {exc})"[:120])
                continue
            if not new:
                continue
            rows.extend(new)
            save()
            stops = sum(r["pit"] for r in new)
            circuit = new[0]["circuit"]
            print(f"{year} r{rnd:<2} {circuit:<22} {len(new):>5} car-laps {stops:>3} stops")
    save()
    print(f"\n{len(rows)} car-laps -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
