"""The job that arms the recorder so nobody has to remember to.

Two of the first five races were lost to nobody running the launcher. What is
tested here is the part that decides - which race a firing is for, whether to
wait, arm or do nothing, and what launchd is asked to do - because that part
runs with nobody watching and its mistakes look like a quiet Sunday.

The part that starts processes is not run here. `--fire --dry-run` exercises it
by hand, and the launcher it calls has its own tests in `test_race_day.py`.
"""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "auto_arm.py"
spec = importlib.util.spec_from_file_location("auto_arm", SCRIPT)
auto_arm = importlib.util.module_from_spec(spec)
sys.modules["auto_arm"] = auto_arm
spec.loader.exec_module(auto_arm)

DUBLIN = ZoneInfo("Europe/Dublin")


def race(start: datetime, name: str = "United States Grand Prix", location: str = "Austin"):
    return auto_arm.race_from(18, name, location, start)


AUSTIN = race(datetime(2026, 10, 25, 20, 0, tzinfo=UTC))


def at(minutes_before_start: float, of=AUSTIN) -> datetime:
    return of.start - timedelta(minutes=minutes_before_start)


# -- which race, and what to do about it --------------------------------


def test_three_hours_out_it_waits():
    action, found = auto_arm.decide(at(180), [AUSTIN])

    assert (action, found) == ("wait", AUSTIN)


def test_half_an_hour_out_it_arms():
    assert auto_arm.decide(at(30), [AUSTIN])[0] == "arm"


def test_a_firing_after_the_start_still_arms():
    """launchd runs a missed firing when the Mac wakes. Half a race is worth
    having, so a late one arms rather than giving up."""
    assert auto_arm.decide(at(-45), [AUSTIN])[0] == "arm"
    assert auto_arm.decide(at(-150), [AUSTIN])[0] == "arm"


def test_long_after_the_start_it_says_the_race_was_missed():
    action, found = auto_arm.decide(at(-200), [AUSTIN])

    assert (action, found) == ("missed", AUSTIN)


def test_with_no_race_near_it_does_nothing():
    """StartCalendarInterval has no year, so every firing happens again next
    October. It has to find nothing and leave."""
    a_year_on = AUSTIN.start + timedelta(days=365) - timedelta(minutes=30)

    assert auto_arm.decide(a_year_on, [AUSTIN]) == ("nothing", None)
    assert auto_arm.decide(at(60 * 24 * 3), [AUSTIN]) == ("nothing", None)


def test_it_picks_the_race_it_was_fired_for():
    mexico = race(datetime(2026, 11, 1, 20, 0, tzinfo=UTC), "Mexico City Grand Prix", "Mexico City")

    assert auto_arm.decide(at(30, mexico), [AUSTIN, mexico])[1] == mexico
    assert auto_arm.decide(at(30, AUSTIN), [AUSTIN, mexico])[1] == AUSTIN


# -- names: the same ones the hand-armed races used ---------------------


def test_names_are_plain_ascii_and_match_the_house_style():
    sao_paulo = race(datetime(2026, 11, 8, 17, 0, tzinfo=UTC), "São Paulo Grand Prix", "São Paulo")

    assert AUSTIN.slug == "2026-austin-race"
    assert AUSTIN.session == "2026 United States GP"
    # The ledger's file name is made from the session, and the recording's from
    # the slug. Neither should depend on how a filesystem feels about a tilde.
    assert sao_paulo.slug == "2026-sao-paulo-race"
    assert sao_paulo.session == "2026 Sao Paulo GP"


# -- what the launcher is asked for --------------------------------------


def test_the_recording_ends_at_the_same_moment_however_late_it_was_armed():
    on_time = auto_arm.recording_minutes(AUSTIN, at(30))
    late = auto_arm.recording_minutes(AUSTIN, at(-40))

    assert on_time == 330
    assert late == 260
    assert at(30) + timedelta(minutes=on_time) == at(-40) + timedelta(minutes=late)


def test_an_early_firing_does_not_lengthen_the_recording():
    """Armed three hours out, the launcher waits for its start time. The length
    is counted from there, not from when it was asked."""
    assert auto_arm.recording_minutes(AUSTIN, at(180)) == 330


def test_launcher_arguments_are_the_ones_the_runbook_types():
    args = auto_arm.launcher_args(AUSTIN, at(30))
    start_at = (AUSTIN.start - timedelta(minutes=30)).astimezone().strftime("%Y-%m-%d %H:%M")

    assert args == [start_at, "2026-austin-race", "2026 United States GP", "", "330"]


# -- what launchd is asked to do -----------------------------------------


def test_each_race_fires_three_hours_and_half_an_hour_before():
    times = [t.astimezone(UTC) for t in auto_arm.firings(AUSTIN)]

    assert times == [at(180), at(30)]


def test_a_race_in_the_small_hours_also_fires_the_evening_before():
    """Las Vegas starts at 04:00 Irish. Three hours before is 01:00, when nobody
    is awake to be told to leave the lid open."""
    vegas = race(
        datetime(2026, 11, 22, 4, 0, tzinfo=DUBLIN).astimezone(UTC),
        "Las Vegas Grand Prix",
        "Las Vegas",
    )
    times = auto_arm.firings(vegas)
    local_start = vegas.local

    assert len(times) == 3
    assert (times[0].hour, times[0].minute) == (21, 0)
    assert times[0].date() == (local_start - timedelta(days=1)).date()


def test_an_afternoon_race_gets_no_evening_firing():
    afternoon = race(
        datetime(2026, 12, 6, 13, 0, tzinfo=DUBLIN).astimezone(UTC), "Abu Dhabi Grand Prix"
    )
    # Judged on this machine's clock, which is the one launchd fires on.
    expected = 3 if afternoon.local.hour < auto_arm.OVERNIGHT_BEFORE_HOUR else 2

    assert len(auto_arm.firings(afternoon)) == expected


def test_races_already_run_are_not_scheduled():
    mexico = race(datetime(2026, 11, 1, 20, 0, tzinfo=UTC), "Mexico City Grand Prix", "Mexico City")
    after_austin = AUSTIN.start + timedelta(days=1)

    intervals = auto_arm.calendar_intervals([AUSTIN, mexico], after_austin)

    assert len(intervals) == len(auto_arm.firings(mexico))
    assert all(set(i) == {"Month", "Day", "Hour", "Minute"} for i in intervals)


def test_the_plist_is_one_launchd_can_read():
    """Built with plistlib. A hand-written one with a raw ampersand in it was
    accepted by launchctl on 5 September and would never have fired."""
    raw = auto_arm.launchd_plist([AUSTIN], at(60 * 24), Path("/tmp/venv/bin/python"))
    loaded = plistlib.loads(raw)

    assert loaded["Label"] == "com.pitwall.autoarm"
    assert loaded["ProgramArguments"][-1] == "--fire"
    assert loaded["ProgramArguments"][0] == "/tmp/venv/bin/python"
    assert len(loaded["StartCalendarInterval"]) == len(auto_arm.firings(AUSTIN))
    assert loaded["RunAtLoad"] is False


# -- the calendar file ---------------------------------------------------


def test_the_calendar_survives_a_round_trip(tmp_path):
    path = tmp_path / "calendar.json"
    sao_paulo = race(datetime(2026, 11, 8, 17, 0, tzinfo=UTC), "São Paulo Grand Prix", "São Paulo")
    auto_arm.save_calendar([sao_paulo, AUSTIN], path)

    assert auto_arm.load_calendar(path) == [AUSTIN, sao_paulo]


@pytest.mark.parametrize("minutes", [30, 0, -150])
def test_the_arm_window_includes_its_edges(minutes):
    assert auto_arm.decide(at(minutes), [AUSTIN])[0] == "arm"


# -- keeping the calendar current ------------------------------------------

BAHRAIN_2027 = auto_arm.race_from(
    1, "Bahrain Grand Prix", "Sakhir", datetime(2027, 3, 14, 15, 0, tzinfo=UTC)
)
DECEMBER = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def schedules(by_year):
    def fetch(year):
        return by_year.get(year, [])

    return fetch


def test_once_the_season_is_over_it_schedules_the_next():
    """Installing in December used to find nothing left in the year and schedule nothing."""
    fetch = schedules({2026: [AUSTIN], 2027: [BAHRAIN_2027]})

    assert auto_arm.upcoming(DECEMBER, fetch) == [BAHRAIN_2027]


def test_mid_season_it_schedules_the_rest_of_this_one():
    fetch = schedules({2026: [AUSTIN], 2027: [BAHRAIN_2027]})

    assert auto_arm.upcoming(at(60 * 24 * 7), fetch) == [AUSTIN]


def test_with_no_schedule_published_there_is_nothing_to_schedule():
    assert auto_arm.upcoming(DECEMBER, schedules({2026: [AUSTIN]})) == []


def test_a_moved_race_is_a_change():
    moved = auto_arm.race_from(
        1, "Bahrain Grand Prix", "Sakhir", BAHRAIN_2027.start + timedelta(minutes=30)
    )

    assert auto_arm.calendar_changed([BAHRAIN_2027], [moved], DECEMBER)
    assert not auto_arm.calendar_changed([BAHRAIN_2027], [BAHRAIN_2027], DECEMBER)


def test_races_already_run_are_not_a_change():
    assert not auto_arm.calendar_changed([AUSTIN, BAHRAIN_2027], [BAHRAIN_2027], DECEMBER)


def test_the_refresh_plist_fires_weekly():
    loaded = plistlib.loads(auto_arm.refresh_plist(Path("/tmp/venv/bin/python")))

    assert loaded["Label"] == "com.pitwall.autoarm.refresh"
    assert loaded["ProgramArguments"][-1] == "--refresh"
    assert loaded["StartCalendarInterval"] == [{"Weekday": 1, "Hour": 10, "Minute": 0}]
    assert loaded["RunAtLoad"] is False


@pytest.fixture
def refresh_world(tmp_path, monkeypatch):
    """A calendar file in a temporary folder, and a record of what would be reloaded."""
    calendar = tmp_path / "race_calendar.json"
    monkeypatch.setattr(auto_arm, "CALENDAR", calendar)
    monkeypatch.setattr(auto_arm, "QUIET", True)
    monkeypatch.setattr(auto_arm, "recorder_running", lambda: "")
    monkeypatch.setattr(auto_arm, "interpreter", lambda: Path("/tmp/venv/bin/python"))
    reloaded = []

    def schedule_races(races, now, python):
        auto_arm.save_calendar(races, calendar)
        reloaded.append(races)
        return True

    monkeypatch.setattr(auto_arm, "schedule_races", schedule_races)
    return calendar, reloaded


def test_the_refresh_reschedules_when_next_season_is_published(refresh_world, monkeypatch):
    calendar, reloaded = refresh_world
    auto_arm.save_calendar([AUSTIN], calendar)
    monkeypatch.setattr(auto_arm, "fetch_schedule", schedules({2027: [BAHRAIN_2027]}))

    assert auto_arm.refresh(DECEMBER) == 0
    assert reloaded == [[BAHRAIN_2027]]
    assert auto_arm.load_calendar(calendar) == [BAHRAIN_2027]


def test_the_refresh_leaves_an_unchanged_calendar_alone(refresh_world, monkeypatch):
    calendar, reloaded = refresh_world
    auto_arm.save_calendar([BAHRAIN_2027], calendar)
    monkeypatch.setattr(auto_arm, "fetch_schedule", schedules({2027: [BAHRAIN_2027]}))

    assert auto_arm.refresh(DECEMBER) == 0
    assert reloaded == []


def test_the_refresh_never_reloads_the_job_near_a_race(refresh_world, monkeypatch):
    """Reloading an agent stops the process it started, and that may be the recorder."""
    calendar, reloaded = refresh_world
    auto_arm.save_calendar([AUSTIN], calendar)
    moved = race(AUSTIN.start + timedelta(hours=1))
    monkeypatch.setattr(auto_arm, "fetch_schedule", schedules({2026: [moved]}))

    assert auto_arm.refresh(at(60)) == 0
    assert reloaded == []


def test_the_refresh_never_reloads_the_job_while_recording(refresh_world, monkeypatch):
    calendar, reloaded = refresh_world
    auto_arm.save_calendar([AUSTIN], calendar)
    monkeypatch.setattr(auto_arm, "recorder_running", lambda: "record.py data/raw/x.txt")
    monkeypatch.setattr(auto_arm, "fetch_schedule", schedules({2027: [BAHRAIN_2027]}))

    assert auto_arm.refresh(DECEMBER) == 0
    assert reloaded == []


def test_a_failed_fetch_keeps_the_calendar(refresh_world, monkeypatch):
    calendar, reloaded = refresh_world
    auto_arm.save_calendar([BAHRAIN_2027], calendar)

    def offline(year):
        raise ConnectionError("no network")

    monkeypatch.setattr(auto_arm, "fetch_schedule", offline)

    assert auto_arm.refresh(DECEMBER) == 0
    assert reloaded == []
    assert auto_arm.load_calendar(calendar) == [BAHRAIN_2027]


def test_a_race_with_no_time_yet_is_left_out(monkeypatch):
    import fastf1
    import pandas as pd

    events = pd.DataFrame(
        [
            {
                "RoundNumber": 1,
                "EventName": "Bahrain Grand Prix",
                "Location": "Sakhir",
                "Session5": "Race",
                "Session5DateUtc": pd.Timestamp("2027-03-14 15:00"),
            },
            {
                "RoundNumber": 2,
                "EventName": "Saudi Arabian Grand Prix",
                "Location": "Jeddah",
                "Session5": "Race",
                "Session5DateUtc": pd.NaT,
            },
        ]
    )
    monkeypatch.setattr(fastf1, "get_event_schedule", lambda season: events)

    assert auto_arm.fetch_schedule(2027) == [BAHRAIN_2027]


# -- starting a recorder, and stopping one --------------------------------

STUB = """#!/bin/bash
# Stands in for race_day.sh: passes its dry run, then runs until told to stop.
if [[ "$1" == "--dry-run" ]]; then echo "dry run OK - stub"; exit 0; fi
trap 'echo stopped > "$MARK"; exit 0' TERM
printf '%s\n' "$@" > "$MARK.args"
while :; do sleep 0.2; done
"""


def _fire_against_a_stub(tmp_path, *, starts_in_minutes: float, stub: str = STUB):
    launcher = tmp_path / "launcher.sh"
    launcher.write_text(stub)
    start = datetime.now(UTC) + timedelta(minutes=starts_in_minutes)
    calendar = tmp_path / "calendar.json"
    auto_arm.save_calendar([race(start)], calendar)
    env = {
        **os.environ,
        "AUTO_ARM_LAUNCHER": str(launcher),
        "AUTO_ARM_CALENDAR": str(calendar),
        "AUTO_ARM_SETTLE": "1",
        "AUTO_ARM_QUIET": "1",
        "MARK": str(tmp_path / "mark"),
    }
    return subprocess.Popen(
        [sys.executable, str(SCRIPT), "--fire"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _wait_for(path: Path, seconds: float = 20.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if path.exists():
            return True
        time.sleep(0.1)
    return False


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and bash")
def test_a_firing_starts_the_recorder_and_stopping_the_job_stops_it(tmp_path):
    """The whole point of staying with the launcher instead of leaving it
    behind: when launchd stops this job, the recorder must get the signal too,
    or its trap never runs and a connection to the feed is left open."""
    if auto_arm.recorder_running():
        pytest.skip("a real recorder is running on this machine")
    job = _fire_against_a_stub(tmp_path, starts_in_minutes=10)
    try:
        assert _wait_for(tmp_path / "mark.args"), (
            job.stdout.read() if job.poll() else "never started"
        )
        args = (tmp_path / "mark.args").read_text().splitlines()
        assert args[1:4] == ["2026-austin-race", "2026 United States GP", ""]

        time.sleep(1.5)  # past the settle, so the handler is installed
        job.send_signal(signal.SIGTERM)
        job.wait(timeout=20)
    finally:
        if job.poll() is None:
            job.kill()

    assert (tmp_path / "mark").read_text().strip() == "stopped"


@pytest.mark.skipif(sys.platform == "win32", reason="bash")
def test_a_failed_dry_run_starts_nothing(tmp_path):
    """The runbook's rule, kept by the machine: anything but OK, and do not arm."""
    if auto_arm.recorder_running():
        pytest.skip("a real recorder is running on this machine")
    broken = STUB.replace('echo "dry run OK - stub"; exit 0', 'echo "dry run FAILED"; exit 1')
    job = _fire_against_a_stub(tmp_path, starts_in_minutes=10, stub=broken)
    output, _ = job.communicate(timeout=30)

    assert job.returncode == 1
    assert "NOT started" in output
    assert not (tmp_path / "mark.args").exists()


def test_the_real_calendar_is_well_formed():
    """The file launchd's firings are decided from. If it is missing the job
    was never installed, which is not this test's business."""
    path = SCRIPT.parent / "race_calendar.json"
    if not path.exists():
        pytest.skip("not installed")
    races = auto_arm.load_calendar(path)

    assert races == sorted(races, key=lambda r: r.start)
    for item in json.loads(path.read_text()):
        assert item["slug"].isascii() and item["session"].isascii()
        assert item["slug"].endswith("-race")


# -- telling a recorder from something that mentions one ------------------


@pytest.mark.parametrize(
    "command",
    [
        "/bin/bash /Users/x/pitwall/scripts/race_day.sh 2026-11-01 19:30 slug 2026 GP  329",
        "bash ./scripts/race_day.sh 2026-10-04 09:12 slug 2026 GP  300",
        "/Users/x/.venv/bin/python3 /Users/x/.venv/bin/pitwall dashboard --record f",
        "/Users/x/.venv/bin/pitwall dashboard --record f",
        ".venv/bin/python -m pitwall dashboard --record f",
        "/usr/bin/python3 scripts/record.py data/raw/x.txt",
    ],
)
def test_what_is_a_recorder(command):
    assert auto_arm.is_recorder(command)


@pytest.mark.parametrize(
    "command",
    [
        # The one that happened: a shell whose text contains the words.
        "/bin/zsh -c ps -axo pid,command | grep -E 'race_day\\.sh|pitwall dashboard'",
        "/bin/zsh -c ./scripts/race_day.sh --dry-run tonight",
        "vim scripts/race_day.sh",
        "less docs/RACE_DAY.md scripts/race_day.sh",
        "grep -rn pitwall dashboard src",
        "tail -f data/raw/2026-austin-race-engine.log",
        "/Users/x/.venv/bin/python scripts/auto_arm.py --fire",
        ".venv/bin/python -m pitwall report data/raw/x.txt",
        ".venv/bin/python -m pytest tests/test_race_day.py",
        "/Users/x/.venv/bin/pitwall strategy data/raw/x.txt",
        "Python",
        "",
    ],
)
def test_what_only_mentions_one(command):
    """A false yes here stands the job down on race day, with a notification that
    sounds reasonable. It is the worse of the two ways to be wrong."""
    assert not auto_arm.is_recorder(command)


# -- noticing the Mac slept -------------------------------------------------


def test_a_clock_on_time_is_not_a_nap():
    watch = auto_arm.SleepWatch(last=1000.0)

    assert [watch.tick(t) for t in (1010.0, 1020.0, 1075.0)] == [0.0, 0.0, 0.0]
    assert watch.naps == 0


def test_a_jump_in_the_clock_is_a_nap():
    """The shape of the United States GP: a few seconds awake, then fifteen minutes
    gone, over and over."""
    watch = auto_arm.SleepWatch(last=0.0)
    lost = [watch.tick(t) for t in (900.0, 905.0, 1805.0)]

    assert lost == [900.0, 0.0, 900.0]
    assert watch.naps == 2
    assert watch.asleep == 1800.0


def test_a_clean_recording_says_finished():
    title, body = auto_arm.finish_message(AUSTIN, 12.9, 0, auto_arm.SleepWatch(last=0.0))

    assert title == "Pitwall - finished"
    assert "12.9 MB" in body


def test_a_recording_with_naps_does_not_say_finished():
    """What was missing at the United States GP: 2.0 MB against the usual 10, and a
    notification that read as a success."""
    watch = auto_arm.SleepWatch(last=0.0)
    watch.tick(900.0)
    watch.tick(1800.0)
    title, body = auto_arm.finish_message(AUSTIN, 2.0, 0, watch)

    assert title == "Pitwall - recording has gaps"
    assert "30 min" in body
    # Not "it can be rebuilt from the archive": since October 2026 it cannot.
    assert "only copy" in body


# -- a warning must never cost what it warns about --------------------------


def test_an_unreadable_lid_does_not_stop_the_job(monkeypatch):
    """The lid check is a courtesy. When it first went in, a missing `ioreg` raised
    and took the whole firing down with it - found on CI, where Linux has none, and
    every bit as fatal on a race day if the call had failed for any other reason."""
    monkeypatch.setattr(auto_arm, "IOREG", "/nonexistent/ioreg")

    assert auto_arm.lid_closed() is False


def test_an_unreadable_process_list_does_not_stop_the_job(monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("no ps here")

    monkeypatch.setattr(auto_arm.subprocess, "run", broken)

    assert auto_arm.recorder_running() == ""
