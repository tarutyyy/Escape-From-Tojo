"""Check the synthetic test oracle independently of the future matcher."""

import json
from copy import deepcopy
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

DATA = json.loads((Path(__file__).parents[1] / "fixtures/timetable/cases.json").read_text())
SERVICES = DATA["services"]
STATIONS = DATA["stations"]
JST = ZoneInfo("Asia/Tokyo")


def instant(day, clock):
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=JST)


@pytest.mark.parametrize("key", SERVICES)
def test_schedule(key):
    version, calendar, number, direction, stops = SERVICES[key]
    assert version in DATA["versions"] and calendar in {"weekday", "weekend"}
    assert number and direction in {"in", "out"}
    indices = [STATIONS.index(stop[0]) for stop in stops]
    assert indices == sorted(set(indices), reverse=direction == "in")
    assert len(stops) >= 2 and stops[0][2] and stops[-1][1]


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda row: row[0])
def test_expected_position(case):
    check_case(case, SERVICES)


def check_case(case, services):
    name, day, generated, observation, status, key, position = case
    now = datetime.fromisoformat(generated).replace(tzinfo=JST)
    if observation is None or DATA["received_after_seconds"].get(name, 0) >= DATA["valid_seconds"]:
        assert (status, key, position) == ("unknown", None, None)
        return
    number, direction, start, end, delay, reference, terminus = observation
    assert start in STATIONS and (end is None or end in STATIONS)
    assert type(delay) is int and delay >= 0
    if end is not None:
        step = STATIONS.index(end) - STATIONS.index(start)
        assert step == (1 if direction == "out" else -1), "invalid observed segment"
    calendar = "weekend" if instant(day, "00:00").weekday() >= 5 else "weekday"
    candidates = []
    for service_id, (version, days, train, route, stops) in services.items():
        first, last = DATA["versions"][version]
        if not (first <= day <= last and days == calendar and direction == route):
            continue
        if reference is not None and reference != service_id:
            continue
        if number is None and reference is None:
            continue
        if number is not None and number != train:
            continue
        if terminus is not None and terminus != DATA["termini"].get(service_id, stops[-1][0]):
            continue
        candidates.append(service_id)

    if status == "unmatched":
        assert key is position is None and not candidates
        return
    assert status == "unique"
    assert candidates == [key], f"unexpected candidates: {candidates}"
    stops = services[key][-1]
    origin = instant(day, stops[0][2])

    def event(clock):
        value = instant(day, clock)
        return value + timedelta(days=value < origin)

    assert any(
        [left[0], right[0]] == position and event(left[2]) < now < event(right[1])
        for left, right in pairwise(stops)
    )

    # Synthetic trains run at a constant offset from their scheduled events.
    scheduled = now - timedelta(seconds=delay)
    order = STATIONS if direction == "out" else STATIONS[::-1]
    assert any(
        event(left[2]) <= scheduled < event(right[1])
        and order.index(left[0]) <= order.index(start)
        and order.index(end or start) <= order.index(right[0])
        for left, right in pairwise(stops)
    ), "observation inconsistent with delay"


def example(name):
    return deepcopy(next(row for row in DATA["cases"] if row[0] == name))


def test_reject_duplicate_candidate():
    services = {**SERVICES, "duplicate": SERVICES["local"]}
    with pytest.raises(AssertionError, match="unexpected candidates"):
        check_case(example("on_time"), services)


@pytest.mark.parametrize(
    ("name", "field", "value", "reason"),
    [
        ("delay", 4, 0, "observation inconsistent with delay"),
        ("on_time", 3, "A", "invalid observed segment"),
        ("weekend", 0, "999", "unexpected candidates"),
    ],
)
def test_reject_corrupt_observation(name, field, value, reason):
    case = example(name)
    case[3][field] = value
    with pytest.raises(AssertionError, match=reason):
        check_case(case, SERVICES)
