import json
from datetime import date, datetime, time
from pathlib import Path

import pytest

from tojo.timetable.calendar import ScheduleUnavailable, select_day, service_day
from tojo.timetable.plan import normalize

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
