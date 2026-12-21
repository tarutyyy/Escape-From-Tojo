import json
import socket
from datetime import datetime, time, timedelta
from threading import Event

import httpx
import pytest

from tojo.collector import operating as op
from tojo.collector import trial
from tojo.collector.client import Result
from tojo.collector.schemas import RAILWAY, Train
from tojo.collector.shadow import Shadow
from tojo.collector.static_plan import download, prepare
from tojo.timetable.calendar import ScheduleUnavailable, select_day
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

    def finish(db, attempt, result, summary, service, detection=None):
        writes.append(
            (
                result.outcome,
                summary,
                (*service[:-1], service[-1].obj) if service else None,
                detection,
            )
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


RAIL = {
    "owl:sameAs": RAILWAY,
    "odpt:stationOrder": [
        {"odpt:index": 1, "odpt:station": "A"},
        {"odpt:index": 2, "odpt:station": "B"},
    ],
    "odpt:operator": "synthetic",
    "odpt:ascendingRailDirection": "odpt.RailDirection:Outbound",
    "odpt:descendingRailDirection": "odpt.RailDirection:Inbound",
}
PLAN = {
    "owl:sameAs": "one",
    "odpt:operator": "synthetic",
    "odpt:railway": RAILWAY,
    "odpt:calendar": "odpt.Calendar:Weekday",
    "odpt:trainNumber": "1",
    "odpt:railDirection": "odpt.RailDirection:Outbound",
    "odpt:destinationStation": ["B"],
    "odpt:trainTimetableObject": [
        {"odpt:departureStation": "A", "odpt:departureTime": "08:00"},
        {"odpt:arrivalStation": "B", "odpt:arrivalTime": "08:05"},
    ],
}


@pytest.mark.parametrize(
    "status,headers,size",
    [
        (429, {}, 1),
        (200, {"Retry-After": "30"}, 1),
        (200, {"X-RateLimit-Remaining-Day": "0"}, 1),
        (200, {}, 0),
        (200, {}, 1000),
    ],
)
def test_no_retry_or_truncated_plan(status, headers, size):
    calls = []

    def respond(request):
        calls.append(request.url.path)
        return httpx.Response(status, headers=headers, json=[RAIL] * size)

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(ScheduleUnavailable),
    ):
        download(client, "demo", "weekday", lambda: True)
    assert calls == ["/api/v4/odpt:Railway"]


def test_static_queries_and_directions():
    def respond(request):
        if request.url.path.endswith(":Railway"):
            assert request.url.params["owl:sameAs"] == RAILWAY
            return httpx.Response(200, json=[RAIL])
        assert request.url.path.endswith(":TrainTimetable")
        assert request.url.params["odpt:calendar"] == "odpt.Calendar:Weekday"
        return httpx.Response(200, json=[PLAN])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        rail, rows = download(client, "demo", "weekday", lambda: True)
    network = prepare(rail, rows, NOW.date(), "weekday", time(3))
    row = TRAIN_ROW.model_copy(update={"direction": "odpt.RailDirection:Outbound"})
    worker = Shadow(clock=lambda: NOW)
    try:
        worker.replace(network)
        worker.submit(NOW, [row])
        wait_for(worker, "unique")
        assert row.direction == "odpt.RailDirection:Outbound"
    finally:
        worker.close()
    with pytest.raises(ScheduleUnavailable):
        prepare(rail, rows * 2, NOW.date(), "weekday", time(3))


@pytest.mark.parametrize("wrong_version", [True, False])
def test_trial_control(monkeypatch, tmp_path, wrong_version):
    class Clock:
        @staticmethod
        def now(tz):
            return NOW

    monkeypatch.setattr(trial, "datetime", Clock)
    monkeypatch.setattr(trial, "STOP", tmp_path / "stop")
    monkeypatch.setattr(trial, "STATUS", str(tmp_path / "status"))
    monkeypatch.setattr(trial, "download", lambda *args: (RAIL, [PLAN]))
    version = prepare(RAIL, [PLAN], NOW.date(), "weekday", time(3)).schedule.plan.version
    config = json.dumps(
        {
            "day": str(NOW.date()),
            "calendar": "weekday",
            "cutoff": "03:00",
            "version": "wrong" if wrong_version else version,
        }
    )
    session = trial.start(config, "demo", NOW + timedelta(hours=1))
    worker, _, thread = session
    try:
        if wrong_version:
            thread.join(timeout=2)
            assert worker.closed and worker.network is None
            return
        with worker.condition:
            assert worker.condition.wait_for(lambda: worker.network is not None, timeout=2)
        worker.clock = lambda: NOW
        worker.submit(NOW, [TRAIN_ROW])
        wait_for(worker, "unique")
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(2)
            client.connect(trial.STATUS)
            report = json.loads(client.makefile().read())
        assert report["counts"]["unique"] == 1
        assert "owl:sameAs" not in str(report)
        trial.STOP.touch()
        thread.join(timeout=2)
        assert worker.closed and worker.network is None
    finally:
        trial.stop(session)


@pytest.mark.parametrize(
    "body,expected",
    [
        ("遅延の可能性があります", "遅延の案内"),
        ("運転を再開しました", "運転再開の案内"),
        ("運転見合わせ", "運転見合わせの案内"),
        ("平常通り", "平常運転"),
        ("架空のお知らせ", "案内あり"),
    ],
)
def test_trial_notice_baseline(body, expected):
    sample = op.observe(op.INFO, [ROW | {"odpt:trainInformationText": {"ja": body}}], NOW)
    baseline = op.service_record(op.INFO, sample, baseline=True)
    normal = op.service_record(op.INFO, sample)
    assert baseline[6] == expected
    assert baseline[:6] == normal[:6] and baseline[7] == normal[7]
    if "可能性" in body:
        assert normal[6] == "予告"


def test_static_block_stops_next_request(monkeypatch):
    monkeypatch.setattr(op, "active", lambda *args: True)
    monkeypatch.setattr(op.repository, "acquire", lambda db: None)
    worker = Shadow()
    try:
        worker.blocked.set()
        assert op.collect(None, None, "demo", True, shadow=worker) == 78
    finally:
        worker.close()


def test_departure_only_intermediate_stops():
    rail = RAIL | {
        "odpt:stationOrder": [
            {"odpt:index": i, "odpt:station": s} for i, s in enumerate(("A", "B", "C"), 1)
        ]
    }
    plan = PLAN | {
        "odpt:destinationStation": ["C"],
        "odpt:trainTimetableObject": [
            {"odpt:departureStation": "A", "odpt:departureTime": "08:00"},
            {"odpt:departureStation": "B", "odpt:departureTime": "08:03"},
            {"odpt:arrivalStation": "C", "odpt:arrivalTime": "08:06"},
        ],
    }
    network = prepare(rail, [plan], NOW.date(), "weekday", time(3))
    (service,) = network.schedule.services
    middle = service.stops[1]
    assert middle.arrival == middle.departure == NOW.replace(hour=8, minute=3)
    assert network.schedule.positions(NOW) == {"one": (("A", "B"),)}


def test_stale_status_socket_is_replaced(tmp_path):
    path = str(tmp_path / "status")
    stale = socket.socket(socket.AF_UNIX)
    stale.bind(path)
    stale.close()
    trial._clear_stale(path)
    assert not (tmp_path / "status").exists()
    (tmp_path / "status").write_text("")
    with pytest.raises(OSError):
        trial._clear_stale(path)


def test_runtime_directory_must_be_private(tmp_path):
    directory = tmp_path / "runtime"
    trial._private(directory)
    assert directory.stat().st_mode & 0o777 == 0o700
    directory.chmod(0o777)
    with pytest.raises(OSError):
        trial._private(directory)


def test_trial_labels_only_on_configured_day():
    spec = json.dumps({"day": "2030-03-29", "cutoff": "03:00"})
    assert op.trial_day(spec, NOW)
    assert op.trial_day(spec, NOW.replace(day=30, hour=2, minute=59))
    assert not op.trial_day(spec, NOW.replace(day=30, hour=3))
    assert not op.trial_day(spec, NOW - timedelta(days=1))
    assert not op.trial_day("", NOW)
    assert op.trial_day("{", NOW)
