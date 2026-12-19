from datetime import datetime, time, timedelta

import pytest

from tojo.collector.schemas import RAILWAY, Train
from tojo.timetable.calendar import select_day
from tojo.timetable.comparison import compare
from tojo.timetable.impact import Bounds, Counts, Frame, calls, departure_windows, section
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
    assert section(NET, snap, "out", "A", "D") == Counts(Bounds(2, 2), Bounds(2, 2))
    assert section(NET, snap, "in", "D", "A") == Counts(Bounds(1, 1), Bounds(1, 1))
    with pytest.raises(ValueError):
        section(NET, snap, "in", "A", "D")


def test_no_data_is_not_zero():
    assert section(NET, sample(360), "out", "A", "B") is None
    assert section(NET, sample(360, ("one", "A", "B")), "out", "A", "B") is None


def test_boundary_and_accumulation():
    snap = sample(360, ("one", "A", "B"), ("two", "A", "B"), ("back", "D", "C"))
    counts = section(NET, snap, "out", "A", "B")
    assert counts == Counts(Bounds(1, 2), Bounds(2, 2))
    assert not counts.excess
    late = sample(660, ("one", "A", "B"), ("two", "A", "B"), ("back", "D", "C"))
    counts = section(NET, late, "out", "A", "B")
    assert counts == Counts(Bounds(0, 1), Bounds(2, 2))
    assert counts.excess


def test_skew():
    snap = sample(360, ("one", "A", "B"), ("two", "A", "B"), ("back", "D", "C"))
    snap.rows[0].match.train.generated -= timedelta(seconds=5)
    assert section(NET, snap, "out", "A", "D") is None
    assert section(NET, snap, "out", "A", "D", max_skew=timedelta(seconds=5)).observed == Bounds(
        2, 2
    )


def frame(seconds, first=360, second=660):
    locations = [("back", "D", "C")]
    stopped = set()
    for key, start, departure in [("one", 0, first), ("two", 300, second)]:
        if seconds < start:
            continue
        if seconds < departure - 60:
            locations.append((key, "A", "B"))
        elif seconds < departure:
            stopped.add(key)
            locations.append((key, "B", None))
        else:
            locations.append((key, "B", "C"))
    return Frame(sample(seconds, *locations), frozenset(stopped))


GAP = timedelta(seconds=30)


def test_stopping_services():
    assert list(calls(NET, "B", "out")) == ["one", "two"]
    assert not calls(NET, "B", "in")
    assert not calls(NET, "D", "out")


def test_departure_bracket():
    before, after = frame(330), frame(360)
    (dep,) = departure_windows(NET, "B", "out", before, after, max_gap=GAP)
    assert dep.service == "one"
    assert dep.earliest == BASE + timedelta(seconds=330)
    assert dep.latest == BASE + timedelta(seconds=360)
    assert not departure_windows(NET, "B", "out", Frame(before.snapshot), after, max_gap=GAP)
    assert not departure_windows(NET, "B", "out", frame(300), after, max_gap=GAP)
