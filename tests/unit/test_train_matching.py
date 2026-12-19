import json
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest

from tojo.collector.observer import observe
from tojo.collector.schemas import RAILWAY, TRAIN
from tojo.timetable.calendar import select_day
from tojo.timetable.comparison import compare
from tojo.timetable.demo import render, replay
from tojo.timetable.matching import Network, match
from tojo.timetable.plan import Pattern, build_schedule

NOW = datetime.fromisoformat("2030-03-29T08:02:00+09:00")
ROW = {
    "odpt:railway": RAILWAY,
    "dc:date": NOW.isoformat(),
    "dct:valid": (NOW + timedelta(minutes=5)).isoformat(),
    "owl:sameAs": "one",
    "odpt:fromStation": "A",
    "odpt:toStation": "B",
    "odpt:delay": 0,
}
META = {
    "odpt:trainNumber": "01",
    "odpt:operator": "Synthetic",
    "odpt:railDirection": "out",
    "odpt:destinationStation": ["C"],
    "odpt:trainTimetable": ["local"],
}


@pytest.mark.parametrize("value", [None, {}, False, 12, ["a", "b"], " "])
def test_aggregate_unchanged(value):
    old = observe(TRAIN, [ROW], NOW)
    for meta in [META, dict.fromkeys(META, value)]:
        new = observe(TRAIN, [ROW | meta], NOW)
        assert new.fingerprint() == old.fingerprint()
        assert new.summary(None) == old.summary(None)
        assert new.exclusions == old.exclusions
        assert new.rows[0].destination == "B"
        assert new.rows[0].terminus == ("C" if meta == META else None)


DATA = json.loads((Path(__file__).parents[1] / "fixtures/timetable/cases.json").read_text())
DAY = select_day(NOW, time(3), {"v1": (NOW.date(), NOW.date())}, {})
SCHEDULE = build_schedule(
    DAY, DATA["stations"], {k: Pattern(*v) for k, v in DATA["services"].items()}
)
NET = Network(SCHEDULE, RAILWAY, "Synthetic", tuple(DATA["stations"]), DATA["termini"])


def trains(*changes):
    return observe(TRAIN, [ROW | META | change for change in changes], NOW).rows


@pytest.mark.parametrize(
    "changes",
    [
        {"odpt:trainNumber": "999"},
        {"odpt:railDirection": "in"},
        {"odpt:operator": "Other"},
        {"odpt:destinationStation": "B"},
        {"odpt:trainTimetable": "unknown"},
        {"odpt:trainTimetable": None, "odpt:operator": None},
    ],
)
def test_conflicting_or_missing_fields(changes):
    assert match(NET, trains(changes))[0].status == "unmatched"


def test_competing_claims():
    rows = trains(
        {},
        {"owl:sameAs": "two", "odpt:trainTimetable": None},
        {"owl:sameAs": "three", "odpt:trainNumber": "999"},
    )
    results = match(NET, rows)
    assert [r.status for r in results] == ["ambiguous", "ambiguous", "unmatched"]
    assert all(r.service is None for r in results)


def test_duplicate_plan_and_direct_reference():
    duplicate = replace(SCHEDULE.services[0], identifier="second")
    network = replace(NET, schedule=replace(SCHEDULE, services=(*SCHEDULE.services, duplicate)))
    assert match(network, trains({"odpt:trainTimetable": None}))[0].status == "ambiguous"
    assert match(network, trains({}))[0].service.identifier == "local"


def test_late_after_terminus():
    late = NOW + timedelta(minutes=10)
    rows = observe(
        TRAIN,
        [
            ROW
            | META
            | {
                "dc:date": late.isoformat(),
                "dct:valid": (late + timedelta(minutes=1)).isoformat(),
                "odpt:delay": 600,
            }
        ],
        late,
    ).rows
    assert not SCHEDULE.positions(late)
    assert match(NET, rows)[0].service.identifier == "local"


def test_multiple_references_do_not_fall_back():
    rows = trains({"odpt:trainTimetable": ["local", "unknown"]})
    assert match(NET, rows)[0].status == "unmatched"


def test_generated_not_received():
    rows = trains({})
    later = NOW + timedelta(minutes=4)
    snapshot = compare(NET, rows, NOW, NOW)
    assert snapshot.rows == compare(NET, rows, later, later).rows
    assert snapshot.rows[0].planned == (("A", "B"),)
    assert snapshot.rows[0].offset == (-1, 1)
    assert compare(NET, rows, NOW, rows[0].valid).rows == ()
    assert compare(NET, [], NOW, NOW).reason == "欠測"


def test_inbound_and_unknown_station():
    at = NOW.replace(hour=9, minute=14)
    row = trains({})[0].model_copy(
        update={
            "generated": at,
            "valid": at + timedelta(minutes=1),
            "station": "D",
            "destination": None,
            "number": "23",
            "direction": "in",
            "terminus": "C",
            "timetable": None,
        }
    )
    assert compare(NET, [row], at, at).rows[0].offset == (-1, 0)
    unknown = row.model_copy(update={"station": "X"})
    assert compare(NET, [unknown], at, at).rows[0].offset is None


def test_unseen_and_expiry():
    rows = trains({"odpt:trainNumber": "999"})
    assert compare(NET, rows, NOW, NOW).unseen == ("local",)
    assert not compare(NET, rows, NOW, rows[0].valid).unseen


def test_expiration_does_not_resolve_competing_claims():
    later = NOW + timedelta(seconds=20)
    rows = trains({}, {"owl:sameAs": "two", "dct:valid": later.isoformat()})
    assert compare(NET, rows, NOW, later).rows[0].match.status == "ambiguous"


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda row: row[0])
def test_replay_oracle(case):
    name, _, _, _, status, key, position = case
    snapshot = dict(replay(DATA))[name]
    text = render(snapshot)
    if status == "unknown":
        assert not snapshot.rows and "判定不能" in text and "計画側のみ" not in text
        return
    (result,) = snapshot.rows
    assert result.match.status == status
    if key:
        assert result.match.service.identifier == key
        assert result.planned == (tuple(position),)
        assert not snapshot.unseen
    else:
        assert result.match.service is None and snapshot.unseen
    assert "受信時の古さ" in text and "期限" in text
    if name == "delay":
        assert result.offset == (-2, 0)
        assert "遅延 300秒" in text


def test_unavailable_day_is_not_an_empty_plan():
    tomorrow = NOW + timedelta(days=1)
    row = trains({})[0].model_copy(
        update={"generated": tomorrow, "valid": tomorrow + timedelta(minutes=1)}
    )
    result = compare(NET, [row], tomorrow, tomorrow)
    assert "判定不能" in render(result)
    assert not result.unseen and not result.rows


def test_classification_counts():
    rows = trains({}, {"owl:sameAs": "two"}, {"owl:sameAs": "three", "odpt:trainNumber": "999"})
    result = compare(NET, rows, NOW, NOW)
    statuses = [r.match.status for r in result.rows]
    assert sum(statuses.count(s) for s in ("unique", "ambiguous", "unmatched")) == len(rows) == 3
    assert not result.unseen and "割当競合" in render(result)
