from dataclasses import replace
from datetime import datetime, time, timedelta

import pytest

from tojo.collector.schemas import RAILWAY, Train
from tojo.timetable.calendar import select_day
from tojo.timetable.comparison import compare
from tojo.timetable.impact import Bounds, Counts, Frame, calls, departure_windows, headways, section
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


def sample(seconds, *locations, network=NET):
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
    return compare(network, rows, at, at)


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


def series(end, second):
    return [frame(t, second=second) for t in range(330, end + 1, 30)]


@pytest.mark.parametrize("second,extended", [(660, False), (840, True)])
def test_uniform_delay_and_extended_gap(second, extended):
    (result,) = headways(NET, "B", "out", series(second, second), max_gap=GAP)
    assert result.planned == timedelta(minutes=5)
    assert result.minimum == timedelta(seconds=second - 390)
    assert result.maximum == timedelta(seconds=second - 330)
    assert result.extended is extended
    assert not result.pending


def test_pending_elapsed_only():
    (result,) = headways(NET, "B", "out", series(810, 840), max_gap=GAP)
    assert result.pending and not result.extended
    assert result.minimum == timedelta(seconds=450)


@pytest.mark.parametrize("missing", ["absent", "empty", "partial"])
def test_outage_breaks_interval(missing):
    frames = series(840, 840)
    if missing == "absent":
        del frames[4]
    elif missing == "empty":
        frames[4] = Frame(sample(450))
    else:
        frames[4] = Frame(sample(450, ("one", "B", "C")))
    assert not headways(NET, "B", "out", frames, max_gap=GAP)


def test_approaching_train_has_elapsed_time():
    (interval,) = headways(NET, "B", "out", series(600, 840), max_gap=GAP)
    assert interval.pending and interval.maximum == timedelta(seconds=270)


def test_reception_gap_and_reverse_direction():

    frames = series(840, 840)
    assert not headways(NET, "B", "in", frames, max_gap=GAP)
    snap = frames[4].snapshot
    frames[4] = Frame(replace(snap, received=snap.received + timedelta(seconds=5)))
    assert not headways(NET, "B", "out", frames, max_gap=GAP)


def test_inbound_departure_and_passing_train():
    inbound = Pattern(
        "v1",
        "weekday",
        "4",
        "in",
        [("D", None, "08:00"), ("B", "08:04", "08:05"), ("A", "08:09", None)],
    )
    network = replace(
        NET, schedule=build_schedule(DAY, STATIONS, {"inbound": inbound, "back": PATTERNS["back"]})
    )

    def at(t, end):
        return sample(t, ("inbound", "B", end), ("back", "B", "A"), network=network)

    before = Frame(at(300, None), frozenset({"inbound"}))
    after = Frame(at(330, "A"))
    (event,) = departure_windows(network, "B", "in", before, after, max_gap=GAP)
    assert event.service == "inbound" and event.latest - event.earliest == GAP
    assert list(calls(network, "B", "in")) == ["inbound"]


def test_missing_late_train_after_scheduled_terminus():
    frames = series(1020, 1020)
    (continuous,) = headways(NET, "B", "out", frames, max_gap=GAP)
    assert continuous.extended
    # At 08:15:30 the delayed second train is already outside the planned set.
    frames[20] = Frame(sample(930, ("one", "B", "C"), ("back", "D", "C")))
    assert not frames[20].snapshot.unseen
    assert not headways(NET, "B", "out", frames, max_gap=GAP)
