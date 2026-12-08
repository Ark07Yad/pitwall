#!/usr/bin/env python3
"""Load a race FastF1 can no longer download from our own recording of it.

In October 2026 Formula 1 put its timing archive behind an F1TV login. Every
`livetiming.formula1.com/static` file now answers 401, the 2025 races as well as
the new ones, and FastF1 3.9 added a sign-in for it. Races already in `cache/`
still load; the nine after the Spanish GP never reached it, and every fit in
`data/history/` stopped at round 14.

Those races were recorded here, live, from the same feed the archive is built
from. A recording is SignalR frames; FastF1 reads `[topic, data, timestamp]`
lines. `convert` turns one into the other and `load_race` hands the result to
FastF1 as `livedata`, so the five fit scripts get the same `Session` they would
have got from the archive:

    python scripts/recorded_races.py --check 2026 12 data/raw/2026-netherlands-race.txt

**Checked against a race that is in both.** Zandvoort was recorded live and is
cached from the archive. Loaded both ways, the 1,368 laps agree on every lap
time, compound, tyre age, stint, position, pit-in, pit-out and track status, and
the classification is the same. `--check` repeats that comparison.

**Two things a recording has that the archive does not.**

- *Snapshots after a reconnect.* The first frame of a connection is the whole
  session state. The first one is kept: it is the state before the start. A
  later one, after the socket dropped and came back, repeats every race control
  message, the current track status and each car's pit flags, and FastF1 reads
  those as new events - at Zandvoort, a pit exit for 18 cars at once on lap 40.
  Dropping them is worse: the snapshot is also what restores the state the
  feed sent while the socket was down, and without it 128 Zandvoort lap times
  came out wrong. So a later snapshot is cut to what the feed has not already
  said - pit flags that changed, race control messages not yet seen, a track
  status that moved - and the rest of it, which is state, passes whole.
- *Its own clock.* FastF1 counts session time from the session's start in the
  status series. The archive's files start earlier, so every time here sits a
  constant offset from the archive's. Only differences are used downstream.

**Never through the cache.** FastF1 caches by race, not by source, so a
recording loaded with the cache on would be shadowed by whatever is cached for
that race, and would be written into the cache as if it were the archive's.
Recordings load with the cache disabled.

**Which recordings.** Only races recorded from before the start to after the
flag. The 2026 United States GP slept through 49 minutes of the race and the
Qatar GP was lost to a closed lid; neither is listed.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
import warnings
from pathlib import Path
from typing import Any

warnings.filterwarnings("ignore")
logging.getLogger("fastf1").setLevel(logging.ERROR)

import fastf1  # noqa: E402
from fastf1.livetiming.data import LiveTimingData  # noqa: E402
from fastf1.utils import to_datetime  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from pitwall.feed.replay import _from_signalr  # noqa: E402

RAW = REPO / "data" / "raw"

# (season, round) -> recording, for races the archive can no longer serve. Each
# was recorded from before the start to after the flag; `--check` on each
# reports its laps and any car whose laps run short.
RECORDINGS: dict[tuple[int, int], str] = {
    (2026, 15): "2026-baku-race.txt",
    (2026, 16): "2026-r16-race.txt",
    (2026, 19): "2026-mexico-city-race.txt",
    (2026, 20): "2026-sao-paulo-race.txt",
    (2026, 21): "2026-las-vegas-race.txt",
    (2026, 23): "2026-yas-marina-race.txt",
}

# Streams FastF1 never reads for laps, and the bulk of a recording.
SKIPPED = {"CarData", "Position", "CarData.z", "Position.z"}


class RecordingData(LiveTimingData):
    """FastF1's reader, pointed at lines that are already JSON.

    Two of its habits are wrong for this file. It "fixes" each line by turning
    every apostrophe into a double quote, which breaks any race control message
    with one in it; these lines were written by `json.dumps` and need no fixing.
    And it takes the session start from the first line mentioning both
    `SessionStatus` and `Started` - in a recording that is the snapshot, whose
    status reads `"Started": "Inactive"`. The start is in the status series of
    `SessionData`, which is where the archive's comes from too.
    """

    def _fix_json(self, elem: str) -> str:
        return elem

    def _try_set_correct_start_date(self, data: list[str]) -> None:
        for line in data:
            if not line.startswith('["SessionData"'):
                continue
            _, message, _ = json.loads(line)
            series = message.get("StatusSeries") or []
            entries = series.values() if isinstance(series, dict) else series
            for entry in entries:
                if isinstance(entry, dict) and entry.get("SessionStatus") == "Started":
                    self._start_date = to_datetime(entry["Utc"])
                    return


def _entries(value: Any) -> list[Any]:
    """A feed collection as a list: snapshots send lists, updates send dicts keyed by index."""
    if isinstance(value, dict):
        return list(value.values())
    return list(value) if isinstance(value, list) else []


class Known:
    """What the feed has already said, so a later snapshot can be cut to what is new."""

    FLAGS = ("InPit", "PitOut")

    def __init__(self) -> None:
        self.flags: dict[tuple[str, str], Any] = {}
        self.messages: set[tuple[Any, Any]] = set()
        self.status: Any = None
        self.series: dict[str, set[str]] = {"Series": set(), "StatusSeries": set()}

    def observe(self, topic: str, data: Any) -> None:
        if not isinstance(data, dict):
            return
        if topic == "TimingData":
            for number, line in (data.get("Lines") or {}).items():
                if isinstance(line, dict):
                    for flag in self.FLAGS:
                        if flag in line:
                            self.flags[(str(number), flag)] = line[flag]
        elif topic == "RaceControlMessages":
            for message in _entries(data.get("Messages")):
                if isinstance(message, dict):
                    self.messages.add((message.get("Utc"), message.get("Message")))
        elif topic == "TrackStatus":
            self.status = data.get("Status", self.status)
        elif topic == "SessionData":
            for key, seen in self.series.items():
                for entry in _entries(data.get(key)):
                    seen.add(json.dumps(entry, sort_keys=True))

    def new_part(self, topic: str, data: Any) -> Any:
        """The part of a reconnect snapshot's `topic` that the feed has not already sent.

        `None` when there is nothing new. Topics not listed are state, not events,
        and pass whole: FastF1 merges them as the archive's own keyframes are merged.
        """
        if not isinstance(data, dict):
            return data
        if topic == "TimingData":
            lines = {}
            for number, line in (data.get("Lines") or {}).items():
                if not isinstance(line, dict):
                    continue
                # `InPit: false` reads as leaving the pits. Repeated for every
                # car, it is a pit exit for the whole field at the reconnect.
                lines[number] = {
                    key: value
                    for key, value in line.items()
                    if key not in self.FLAGS or self.flags.get((str(number), key)) != value
                }
            return {**data, "Lines": lines}
        if topic == "RaceControlMessages":
            fresh = [
                m
                for m in _entries(data.get("Messages"))
                if isinstance(m, dict) and (m.get("Utc"), m.get("Message")) not in self.messages
            ]
            return {"Messages": fresh} if fresh else None
        if topic == "TrackStatus":
            return None if data.get("Status") == self.status else data
        if topic == "SessionData":
            out = {}
            for key, seen in self.series.items():
                fresh = [
                    e for e in _entries(data.get(key)) if json.dumps(e, sort_keys=True) not in seen
                ]
                if fresh:
                    out[key] = fresh
            return out or None
        return data


def convert(recording: Path, out: Path) -> dict[str, int]:
    """Write `recording` as FastF1 livedata lines. Returns how many reconnects it held."""
    counts = {"events": 0, "reconnects": 0}
    known = Known()
    held: list[tuple[str, Any]] = []
    first = True
    with recording.open() as source, out.open("w") as target:

        def write(topic: str, data: Any, stamp: str) -> None:
            known.observe(topic, data)
            target.write(json.dumps([topic, data, stamp]) + "\n")
            counts["events"] += 1

        for line in source:
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(frame, dict):
                continue
            if frame.get("type") == 3:
                topics = [(t, d) for t, d, _ in _from_signalr(frame) if t not in SKIPPED]
                if not first:
                    counts["reconnects"] += 1
                    topics = [(t, known.new_part(t, d)) for t, d in topics]
                    topics = [(t, d) for t, d in topics if d is not None]
                first = False
                held = topics
                continue
            for topic, data, stamp in _from_signalr(frame):
                if topic in SKIPPED or stamp is None:
                    continue
                text = stamp.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                # A snapshot carries no time of its own; it is the state as of
                # the first update after it.
                for held_topic, held_data in held:
                    write(held_topic, held_data, text)
                held = []
                write(topic, data, text)
    if not counts["events"]:
        # The July recordings are `[topic, data, timestamp]` lines from an older
        # recorder; none of them is needed here, and a silent empty file would
        # load as a race with no laps.
        raise ValueError(f"{recording.name}: no SignalR frames - not a raw recording")
    return counts


def recording_for(season: int, rnd: int) -> Path | None:
    name = RECORDINGS.get((season, rnd))
    if name is None:
        return None
    path = RAW / name
    return path if path.exists() else None


def load_race(season: int, rnd: int, *, laps: bool = True, messages: bool = False) -> Any:
    """The race as a loaded FastF1 session: from the cache, or from our recording."""
    session = fastf1.get_session(season, rnd, "R")
    recording = recording_for(season, rnd)
    if recording is None:
        session.load(laps=laps, telemetry=False, weather=False, messages=messages)
        return session
    with tempfile.TemporaryDirectory() as folder:
        lines = Path(folder) / "livedata.txt"
        convert(recording, lines)
        # FastF1 caches by race, not by source: with the cache on, a cached file
        # would be read in place of the recording, and the recording would be
        # written where the archive's data belongs.
        with fastf1.Cache.disabled():
            session.load(
                laps=laps,
                telemetry=False,
                weather=False,
                messages=messages,
                livedata=RecordingData(str(lines)),
            )
    return session


def short_laps(session: Any) -> dict[str, int]:
    """Classified cars with fewer laps than the result says they ran.

    Laps, not lap times: the archive leaves lap times blank under a safety car
    and on a standing start, so a blank time is not a sign of a gap in the
    recording. A missing lap is.
    """
    out = {}
    for _, row in session.results.iterrows():
        expected = row.get("Laps")
        if expected is None or expected != expected:
            continue
        driver = str(row["Abbreviation"])
        missing = int(expected) - len(session.laps.pick_drivers(driver))
        if missing > 0:
            out[driver] = missing
    return out


def check(season: int, rnd: int, recording: Path) -> int:
    """Compare a recording against the cached archive of the same race."""
    archive = fastf1.get_session(season, rnd, "R")
    archive.load(telemetry=False, weather=False, messages=True)
    with tempfile.TemporaryDirectory() as folder:
        lines = Path(folder) / "livedata.txt"
        counts = convert(recording, lines)
        recorded = fastf1.get_session(season, rnd, "R")
        with fastf1.Cache.disabled():
            recorded.load(
                telemetry=False, weather=False, messages=True, livedata=RecordingData(str(lines))
            )
    print(f"{archive.event['EventName']}: {counts['reconnects']} reconnects")
    columns = ["LapTime", "Compound", "TyreLife", "Stint", "Position", "PitInTime", "PitOutTime"]
    columns.append("TrackStatus")
    keys = ["Driver", "LapNumber"]
    a = archive.laps[keys + columns].set_index(keys)
    b = recorded.laps[keys + columns].set_index(keys)
    joined = a.join(b, rsuffix="_rec", how="outer")
    print(f"laps: archive {len(a)}, recording {len(b)}")
    failures = 0
    for column in columns:
        x, y = joined[column], joined[f"{column}_rec"]
        if column in ("PitInTime", "PitOutTime"):
            same = x.isna() == y.isna()
        elif column == "LapTime":
            same = ((x - y).abs().dt.total_seconds() < 0.0011) | (x.isna() & y.isna())
        else:
            same = (x == y) | (x.isna() & y.isna())
        differ = int((~same).sum())
        failures += differ
        print(f"  {column:<12} {differ:>4} differ")
    statuses = (len(archive.track_status), len(recorded.track_status))
    messages = (len(archive.race_control_messages), len(recorded.race_control_messages))
    print(f"track status changes {statuses[0]} / {statuses[1]}", end=", ")
    print(f"race control {messages[0]} / {messages[1]}")
    same_result = list(archive.results.Abbreviation) == list(recorded.results.Abbreviation)
    print(f"classification {'identical' if same_result else 'DIFFERS'}")
    return 0 if failures == 0 and same_result else 1


def survey() -> int:
    """Load every listed recording and report laps that are missing."""
    status = 0
    for (season, rnd), name in sorted(RECORDINGS.items()):
        session = load_race(season, rnd, messages=True)
        short = short_laps(session)
        laps = session.laps
        stops = int(laps.PitInTime.notna().sum())
        changes = len(session.track_status)
        flag = f"short: {short}" if short else "complete"
        print(
            f"{season} r{rnd:<2} {session.event['EventName']:<26} {name:<28} "
            f"{len(laps):>5} laps {stops:>3} pit-ins {changes:>3} status changes  {flag}"
        )
        if short:
            status = 1
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", default="cache")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", nargs=3, metavar=("SEASON", "ROUND", "RECORDING"))
    group.add_argument("--survey", action="store_true", help="load every listed recording")
    args = parser.parse_args()
    fastf1.Cache.enable_cache(args.cache)
    if args.check:
        season, rnd, path = args.check
        return check(int(season), int(rnd), Path(path))
    return survey()


if __name__ == "__main__":
    raise SystemExit(main())
