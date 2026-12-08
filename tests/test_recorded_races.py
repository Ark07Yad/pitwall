"""Turning our own race recordings into what FastF1 reads.

Since October 2026 F1's timing archive needs an F1TV login, and the races after
round 14 never reached the cache. `scripts/recorded_races.py` feeds FastF1 our
recordings of them instead. Against Zandvoort, which is in both, every lap
agreed - but only once a reconnect's snapshot was cut to what was new in it.
Kept whole it put 18 cars through the pit exit at once; dropped, it cost 128 lap
times. These tests hold that line without a network or a recording.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "recorded_races.py"
spec = importlib.util.spec_from_file_location("recorded_races", SCRIPT)
recorded_races = importlib.util.module_from_spec(spec)
sys.modules["recorded_races"] = recorded_races
spec.loader.exec_module(recorded_races)


def update(topic, data, stamp):
    return {"type": 1, "target": "feed", "arguments": [topic, data, stamp]}


def snapshot(**topics):
    return {"type": 3, "invocationId": "0", "result": topics}


def write(path: Path, frames) -> Path:
    path.write_text("".join(json.dumps(frame) + "\n" for frame in frames))
    return path


def converted(tmp_path: Path, frames) -> list[list]:
    source = write(tmp_path / "recording.txt", frames)
    out = tmp_path / "livedata.txt"
    recorded_races.convert(source, out)
    return [json.loads(line) for line in out.read_text().splitlines()]


MESSAGE = {"Utc": "2026-12-06T12:10:00", "Category": "Other", "Message": "PIT EXIT OPEN"}
PRE_RACE = snapshot(
    TimingData={"Lines": {"1": {"InPit": False, "PitOut": False, "NumberOfLaps": 0}}},
    RaceControlMessages={"Messages": [MESSAGE]},
    TrackStatus={"Status": "1", "Message": "AllClear"},
    SessionData={"StatusSeries": [{"Utc": "2026-12-06T13:03:00", "SessionStatus": "Started"}]},
)


def test_the_first_snapshot_is_kept_and_stamped_with_the_next_update(tmp_path):
    lines = converted(tmp_path, [PRE_RACE, update("Heartbeat", {}, "2026-12-06T12:30:01.5Z")])

    topics = [topic for topic, _, _ in lines]
    assert topics[:4] == ["TimingData", "RaceControlMessages", "TrackStatus", "SessionData"]
    assert topics[-1] == "Heartbeat"
    assert {stamp for _, _, stamp in lines} == {"2026-12-06T12:30:01.500000Z"}


def test_a_reconnect_does_not_put_the_field_through_the_pit_exit(tmp_path):
    """`InPit: false` reads to FastF1 as leaving the pits. A reconnect repeats it
    for every car."""
    reconnect = snapshot(
        TimingData={
            "Lines": {"1": {"InPit": False, "PitOut": False, "NumberOfLaps": 40}},
        }
    )
    lines = converted(
        tmp_path,
        [PRE_RACE, update("Heartbeat", {}, "2026-12-06T12:30:00Z"), reconnect]
        + [update("Heartbeat", {}, "2026-12-06T14:27:12Z")],
    )

    timing = [data for topic, data, _ in lines if topic == "TimingData"]
    assert timing[-1] == {"Lines": {"1": {"NumberOfLaps": 40}}}


def test_a_reconnect_keeps_a_pit_flag_that_changed_while_the_socket_was_down(tmp_path):
    reconnect = snapshot(TimingData={"Lines": {"1": {"InPit": True, "PitOut": False}}})
    lines = converted(
        tmp_path,
        [PRE_RACE, update("Heartbeat", {}, "2026-12-06T12:30:00Z"), reconnect]
        + [update("Heartbeat", {}, "2026-12-06T14:27:12Z")],
    )

    timing = [data for topic, data, _ in lines if topic == "TimingData"]
    assert timing[-1] == {"Lines": {"1": {"InPit": True}}}


def test_a_reconnect_repeats_no_race_control_message_and_no_track_status(tmp_path):
    later = {"Utc": "2026-12-06T14:20:00", "Category": "Flag", "Message": "YELLOW IN SECTOR 2"}
    reconnect = snapshot(
        RaceControlMessages={"Messages": [MESSAGE, later]},
        TrackStatus={"Status": "1", "Message": "AllClear"},
        SessionData={"StatusSeries": [{"Utc": "2026-12-06T13:03:00", "SessionStatus": "Started"}]},
    )
    lines = converted(
        tmp_path,
        [PRE_RACE, update("Heartbeat", {}, "2026-12-06T12:30:00Z"), reconnect]
        + [update("Heartbeat", {}, "2026-12-06T14:27:12Z")],
    )

    after = lines[5:]
    assert [topic for topic, _, _ in after] == ["RaceControlMessages", "Heartbeat"]
    assert after[0][1] == {"Messages": [later]}


def test_a_track_status_that_moved_while_the_socket_was_down_is_kept(tmp_path):
    reconnect = snapshot(TrackStatus={"Status": "4", "Message": "SCDeployed"})
    lines = converted(
        tmp_path,
        [PRE_RACE, update("Heartbeat", {}, "2026-12-06T12:30:00Z"), reconnect]
        + [update("Heartbeat", {}, "2026-12-06T14:27:12Z")],
    )

    status = [data for topic, data, _ in lines if topic == "TrackStatus"]
    assert status[-1] == {"Status": "4", "Message": "SCDeployed"}


def test_telemetry_is_left_out(tmp_path):
    lines = converted(
        tmp_path,
        [
            PRE_RACE,
            update("CarData.z", "compressed", "2026-12-06T12:30:00Z"),
            update("Position.z", "compressed", "2026-12-06T12:30:00Z"),
            update("Heartbeat", {}, "2026-12-06T12:30:01Z"),
        ],
    )

    assert not {"CarData", "Position", "CarData.z", "Position.z"} & {t for t, _, _ in lines}


def test_an_apostrophe_survives(tmp_path):
    """FastF1's own reader turns every apostrophe into a double quote."""
    message = {"Messages": [{"Utc": "x", "Message": "CAR 1 (NOR) DRIVER'S LAP DELETED"}]}
    source = write(
        tmp_path / "recording.txt",
        [PRE_RACE, update("RaceControlMessages", message, "2026-12-06T13:20:00Z")],
    )
    out = tmp_path / "livedata.txt"
    recorded_races.convert(source, out)

    reader = recorded_races.RecordingData(str(out))
    reader.load()

    assert reader.errorcount == 0
    assert reader.get("RaceControlMessages")[-1][1] == message


def test_the_session_starts_when_the_status_series_says_so(tmp_path):
    """Not at the snapshot, whose `SessionStatus` reads `"Started": "Inactive"`."""
    started = {"Utc": "2026-12-06T13:03:28.567Z", "SessionStatus": "Started"}
    frames = [
        snapshot(SessionStatus={"Status": "Inactive", "Started": "Inactive"}),
        update("Heartbeat", {}, "2026-12-06T12:30:00Z"),
        update(
            "SessionData",
            {"StatusSeries": {"1": started}},
            "2026-12-06T13:03:28.6Z",
        ),
    ]
    source = write(tmp_path / "recording.txt", frames)
    out = tmp_path / "livedata.txt"
    recorded_races.convert(source, out)

    reader = recorded_races.RecordingData(str(out))
    reader.load()

    assert str(reader._start_date) == "2026-12-06 13:03:28.567000"


def test_a_file_with_no_frames_is_an_error_not_an_empty_race(tmp_path):
    source = tmp_path / "old-format.txt"
    source.write_text("['Heartbeat', '{}', '']\n")

    with pytest.raises(ValueError, match="no SignalR frames"):
        recorded_races.convert(source, tmp_path / "out.txt")


def test_only_complete_recordings_are_listed():
    """Austin slept through 49 minutes of the race and Qatar was lost."""
    assert (2026, 18) not in recorded_races.RECORDINGS
    assert (2026, 22) not in recorded_races.RECORDINGS
    assert all(name.endswith("-race.txt") for name in recorded_races.RECORDINGS.values())
