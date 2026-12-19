"""Check the synthetic test oracle independently of the future matcher."""

import json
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
    name, day, generated, observation, status, key, position = case
    now = datetime.fromisoformat(generated).replace(tzinfo=JST)
    if observation is None or DATA["received_after_seconds"].get(name, 0) >= DATA["valid_seconds"]:
        assert (status, key, position) == ("unknown", None, None)
        return
    number, direction, start, end, delay, reference, terminus = observation
    assert start in STATIONS and (end is None or end in STATIONS)
    assert delay >= 0
    if status == "unmatched":
        assert key is position is reference is None
        assert number not in {service[2] for service in SERVICES.values()}
        return
    assert status == "unique"
    version, calendar, planned_number, planned_direction, stops = SERVICES[key]
    first, last = DATA["versions"][version]
    assert first <= day <= last
    assert (calendar == "weekend") == (instant(day, "00:00").weekday() >= 5)
    assert direction == planned_direction
    assert reference == key if reference else number == planned_number
    assert terminus is None or terminus == DATA["termini"].get(key, stops[-1][0])
    origin = instant(day, stops[0][2])

    def event(clock):
        value = instant(day, clock)
        return value + timedelta(days=value < origin)

    assert any(
        [left[0], right[0]] == position and event(left[2]) < now < event(right[1])
        for left, right in pairwise(stops)
    )
