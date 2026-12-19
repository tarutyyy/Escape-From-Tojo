from datetime import datetime, time, timedelta

import pytest

from tojo.collector.schemas import RAILWAY, Train
from tojo.collector.shadow import Shadow
from tojo.timetable.calendar import select_day
from tojo.timetable.matching import Network
from tojo.timetable.plan import Pattern, build_schedule

NOW = datetime.fromisoformat("2030-03-29T08:02+09:00")
DAY = select_day(NOW, time(3), {"v": (NOW.date(), NOW.date())}, {})
STATIONS = ("A", "B")
PATTERN = Pattern("v", "weekday", "1", "out", [("A", None, "08:00"), ("B", "08:05", None)])
NET = Network(build_schedule(DAY, STATIONS, {"one": PATTERN}), RAILWAY, "synthetic", STATIONS, {})
ROW = {
    "owl:sameAs": "x",
    "odpt:railway": RAILWAY,
    "odpt:fromStation": "A",
    "odpt:toStation": "B",
    "odpt:trainTimetable": "one",
    "odpt:railDirection": "out",
    "odpt:delay": 0,
    "dc:date": NOW.isoformat(),
    "dct:valid": (NOW + timedelta(minutes=1)).isoformat(),
}
TRAIN_ROW = Train.model_validate(ROW)


def wait_for(worker, key, n=1):
    with worker.condition:
        assert worker.condition.wait_for(lambda: worker.counts[key] >= n, timeout=2)


def test_plan_swap_and_pause():
    worker = Shadow(clock=lambda: NOW)
    try:
        worker.submit(NOW, [TRAIN_ROW])
        assert worker.counts["no_plan"] == 1
        worker.replace(NET)
        worker.submit(NOW, [TRAIN_ROW])
        wait_for(worker, "unique")
        assert worker.groups["out", 8, "unique", "時刻表参照"] == 1
        worker.replace(None)
        worker.submit(NOW, [TRAIN_ROW])
        assert worker.counts["no_plan"] == 2
    finally:
        worker.close()
    assert not worker.worker.is_alive()


def test_capacity():
    with pytest.raises(ValueError):
        Shadow(0)
