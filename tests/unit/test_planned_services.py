import json
from datetime import date, datetime, time
from pathlib import Path

import pytest

from tojo.timetable.calendar import JST, ScheduleUnavailable, select_day, service_day
from tojo.timetable.plan import Pattern, build_schedule, normalize

CUTOFF = time(3)


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [
        ("2030-03-30T00:02+09:00", "2030-03-29"),
        ("2030-03-29T17:59:59Z", "2030-03-29"),
        ("2030-03-30T03:00+09:00", "2030-03-30"),
    ],
)
def test_service_day(stamp, expected):
    assert service_day(datetime.fromisoformat(stamp), CUTOFF) == date.fromisoformat(expected)


def test_naive_timestamp():
    with pytest.raises(ValueError):
        service_day(datetime(2030, 3, 30), CUTOFF)


DATA = json.loads((Path(__file__).parents[1] / "fixtures/timetable/cases.json").read_text())
VERSIONS = {
    key: (date.fromisoformat(start), date.fromisoformat(end))
    for key, (start, end) in DATA["versions"].items()
}


def test_revision_after_midnight():
    before = select_day(datetime.fromisoformat("2030-04-01T02:59+09:00"), CUTOFF, VERSIONS, {})
    after = select_day(datetime.fromisoformat("2030-04-01T03:00+09:00"), CUTOFF, VERSIONS, {})
    assert (before.version, before.calendar) == ("v1", "weekend")
    assert (after.version, after.calendar) == ("v2", "weekday")


def test_holiday_and_unavailable_plans():
    at = datetime.fromisoformat("2030-04-01T08:00+09:00")
    assert select_day(at, CUTOFF, VERSIONS, {at.date(): "weekend"}).calendar == "weekend"
    for versions in [{}, {**VERSIONS, "duplicate": VERSIONS["v2"]}]:
        with pytest.raises(ScheduleUnavailable):
            select_day(at, CUTOFF, versions, {})
    with pytest.raises(ScheduleUnavailable):
        select_day(at, CUTOFF, VERSIONS, {at.date(): None})


def test_overnight_events():
    at = datetime.fromisoformat("2030-03-30T00:02+09:00")
    plan = select_day(at, CUTOFF, VERSIONS, {})
    service = normalize(plan, DATA["stations"], "night", *DATA["services"]["night"][2:])
    assert service.stops[0].departure.isoformat() == "2030-03-29T23:58:00+09:00"
    assert service.stops[1].arrival.isoformat() == "2030-03-30T00:06:00+09:00"


@pytest.mark.parametrize(
    "station,clock",
    [("X", "08:05"), ("A", "08:05"), ("B", "07:59"), ("B", None), ("B", "08:01:30")],
)
def test_bad_events(station, clock):
    plan = select_day(datetime.fromisoformat("2030-03-29T08:00+09:00"), CUTOFF, VERSIONS, {})
    with pytest.raises(ScheduleUnavailable):
        normalize(
            plan,
            DATA["stations"],
            "bad",
            "01",
            "out",
            [("A", None, "08:00"), (station, clock, None)],
        )


PATTERNS = {key: Pattern(*row) for key, row in DATA["services"].items()}


def schedule(at, patterns=PATTERNS):
    return build_schedule(select_day(at, CUTOFF, VERSIONS, {}), DATA["stations"], patterns)


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda row: row[0])
def test_phase_one(case):
    name, day, stamp, _, status, key, position = case
    at = datetime.fromisoformat(stamp).replace(tzinfo=JST)
    timetable = schedule(at)
    assert timetable.plan.day.isoformat() == day
    # The plan still exists when the observation is unusable.
    if status != "unique":
        key = "through" if name == "renumbered" else "local"
        position = ["A", "B"]
    assert timetable.positions(at) == {key: (tuple(position),)}


@pytest.mark.parametrize(
    "clock,expected",
    [
        ("07:59:59", {}),
        ("08:00:00", {"local": (("A", "B"), ("A", "A"))}),
        ("08:04:59", {"local": (("A", "B"), ("B", "B"))}),
        ("08:05:00", {"local": (("B", "C"), ("B", "B"))}),
        ("08:10:59", {"local": (("B", "C"), ("C", "C"))}),
        ("08:11:00", {}),
        ("09:04:30", {"express": (("A", "D"),)}),
    ],
)
def test_minute_boundaries(clock, expected):
    at = datetime.fromisoformat(f"2030-03-29T{clock}+09:00")
    assert schedule(at).positions(at) == expected


def test_simultaneous_trains_and_dwell():
    at = datetime.fromisoformat("2030-03-29T08:05+09:00")
    extra = Pattern(
        "v1",
        "weekday",
        "02",
        "in",
        [("D", None, "08:00"), ("C", "08:03", "08:06"), ("A", "08:15", None)],
    )
    plan = schedule(at, {**PATTERNS, "extra": extra})
    assert plan.positions(at) == {"local": (("B", "C"), ("B", "B")), "extra": (("C", "C"),)}
    with pytest.raises(ScheduleUnavailable):
        plan.positions(datetime.fromisoformat("2030-03-30T08:05+09:00"))


def test_missing_calendar_data():
    at = datetime.fromisoformat("2030-04-06T08:05+09:00")
    with pytest.raises(ScheduleUnavailable):
        schedule(at)


def test_unknown_version_and_incomplete_stop():
    at = datetime.fromisoformat("2030-03-29T08:05+09:00")
    unknown = select_day(at, CUTOFF, {"v3": VERSIONS["v1"]}, {})
    with pytest.raises(ScheduleUnavailable):
        build_schedule(unknown, DATA["stations"], PATTERNS)
    broken = Pattern("v1", "weekday", "02", "out", [("A", None, "08:00"), ("B", "08:05")])
    with pytest.raises(ScheduleUnavailable):
        schedule(at, {**PATTERNS, "broken": broken})
