from datetime import datetime, time, timedelta
from threading import Event

import pytest

from tojo.collector import operating as op
from tojo.collector.client import Result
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


def test_drop_oldest_and_stop(monkeypatch):
    entered, release = Event(), Event()
    worker = Shadow(1, clock=lambda: NOW)
    worker.replace(NET)
    original = worker._measure

    def slow(*args):
        entered.set()
        assert release.wait(3)
        return original(*args)

    monkeypatch.setattr(worker, "_measure", slow)
    try:
        worker.submit(NOW, [TRAIN_ROW])
        assert entered.wait(2)
        worker.submit(NOW, [])
        worker.submit(NOW, [TRAIN_ROW])
        assert worker.counts["dropped"] == 1
        release.set()
        wait_for(worker, "unique", 2)
        assert not worker.counts["gaps"]
    finally:
        release.set()
        worker.close()
    worker.submit(NOW, [TRAIN_ROW])
    assert not worker.pending


def test_failure_isolation_expiration_and_restart(monkeypatch):
    worker = Shadow(clock=lambda: NOW)
    worker.replace(NET)

    def broken(*args):
        raise RuntimeError("comparison failed")

    try:
        with monkeypatch.context() as context:
            context.setattr(worker, "_measure", broken)
            worker.submit(NOW, [TRAIN_ROW])
            wait_for(worker, "errors")
        worker.submit(NOW, [TRAIN_ROW])
        wait_for(worker, "unique")
    finally:
        worker.close()
    restarted = Shadow(clock=lambda: TRAIN_ROW.valid)
    try:
        restarted.replace(NET)
        restarted.submit(NOW, [TRAIN_ROW])
        wait_for(restarted, "gaps")
        assert not restarted.counts["unique"]
    finally:
        restarted.close()


def test_same_writes_and_requests(monkeypatch):
    writes, requests = [], []

    class Clock:
        @staticmethod
        def now(tz):
            return NOW

    monkeypatch.setattr(op, "datetime", Clock)
    monkeypatch.setattr(op, "active", lambda *args: True)
    monkeypatch.setattr(op, "monotonic", lambda: 0)
    monkeypatch.setattr(op, "sleep", lambda delay: None)
    monkeypatch.setattr(op.repository, "acquire", lambda db: None)
    monkeypatch.setattr(op.repository, "reserve", lambda db, ep, t: 1)

    def finish(db, attempt, result, summary, service):
        writes.append(
            (result.outcome, summary, (*service[:-1], service[-1].obj) if service else None)
        )

    def fetch(client, endpoint, key):
        requests.append(endpoint)
        assert len(requests) <= 3
        if len(requests) == 3:
            return Result("http_error", NOW, 1, 429)
        return Result("ok", NOW, 1, 200, payload=[ROW] if endpoint == op.TRAIN else [])

    monkeypatch.setattr(op.repository, "finish", finish)
    monkeypatch.setattr(op, "fetch", fetch)

    def replay(worker):
        requests.clear()
        writes.clear()
        assert op.collect(None, None, "fake", True, shadow=worker) == 78
        assert requests == [op.TRAIN, op.INFO, op.TRAIN]
        return writes.copy()

    class Broken:
        def submit(self, *args):
            raise RuntimeError

    baseline = replay(None)
    assert baseline[0][2][:2] == (1, 0)
    worker = Shadow(clock=lambda: NOW)
    try:
        worker.replace(NET)
        assert replay(worker) == baseline
        wait_for(worker, "unique")
        assert replay(Broken()) == baseline
    finally:
        worker.close()
    assert replay(None) == baseline
