from datetime import datetime, time, timedelta

import pytest

from tojo.collector.schemas import RAILWAY, Train
from tojo.timetable.calendar import select_day
from tojo.timetable.comparison import compare
from tojo.timetable.impact import Counts, section
from tojo.timetable.matching import Network
from tojo.timetable.plan import Pattern, build_schedule

BASE = datetime.fromisoformat("2030-03-29T08:00+09:00")
DAY = select_day(BASE, time(3), {"v1": (BASE.date(), BASE.date())}, {})
STATIONS = tuple("ABCD")
PATTERNS = {
    "one": Pattern(
        "v1",
        "weekday",
        "1",
        "out",
        [("A", None, "08:00"), ("B", "08:03", "08:05"), ("D", "08:09", None)],
    ),
    "two": Pattern(
        "v1",
        "weekday",
        "2",
        "out",
        [("A", None, "08:05"), ("B", "08:08", "08:10"), ("D", "08:14", None)],
    ),
    "back": Pattern("v1", "weekday", "3", "in", [("D", None, "08:00"), ("A", "08:15", None)]),
}
NET = Network(build_schedule(DAY, STATIONS, PATTERNS), RAILWAY, "synthetic", STATIONS, {})


def sample(seconds, *locations):
    at = BASE + timedelta(seconds=seconds)
    rows = [
        Train.model_validate(
            {
                "owl:sameAs": key,
                "odpt:railway": RAILWAY,
                "odpt:fromStation": a,
                "odpt:toStation": b,
                "odpt:trainTimetable": key,
                "odpt:delay": 0,
                "dc:date": at.isoformat(),
                "dct:valid": (at + timedelta(minutes=1)).isoformat(),
            }
        )
        for key, a, b in locations
    ]
    return compare(NET, rows, at, at)


def test_direction():
    snap = sample(360, ("one", "A", "B"), ("two", "A", "B"), ("back", "D", "C"))
    assert section(NET, snap, "out", "A", "D") == Counts(2, 2)
    assert section(NET, snap, "in", "D", "A") == Counts(1, 1)
    with pytest.raises(ValueError):
        section(NET, snap, "in", "A", "D")


def test_no_data_is_not_zero():
    assert section(NET, sample(360), "out", "A", "B") is None
    assert section(NET, sample(360, ("one", "A", "B")), "out", "A", "B") is None
