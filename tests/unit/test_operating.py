import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tojo.collector import operating as op
from tojo.collector.client import Result


@pytest.fixture(autouse=True)
def isolate_impact(tmp_path, monkeypatch):
    monkeypatch.setattr(op.impact, "PATH", tmp_path / "impact.json")


def at(hour, minute):
    return datetime(2026, 12, 17, hour, minute, tzinfo=op.JST)


@pytest.mark.parametrize(
    ("hour", "minute", "running"),
    [
        (4, 29, False),
        (4, 30, True),
        (8, 0, True),
        (23, 59, True),
        (0, 0, True),
        (1, 59, True),
        (2, 0, False),
        (3, 0, False),
    ],
)
def test_hours(hour, minute, running):
    assert op.active(at(hour, minute).astimezone(UTC)) is running


def test_extension_and_cutoff():
    now = at(1, 59)
    row = SimpleNamespace(delay=600, valid=at(2, 5))
    sample = SimpleNamespace(rows=[row])
    until = op.extension(sample, now)
    assert op.active(at(2, 0), until)
    assert not op.active(at(2, 1), until)
    assert not op.active(at(3, 0), at(3, 10))
    assert not op.active(op.END, op.END + timedelta(minutes=5))
    row.valid = at(2, 0)
    assert not op.active(at(2, 0), op.extension(sample, now))
    row.delay = 599
    assert op.extension(sample, now) is None


@pytest.mark.parametrize("code", [401, 403, 429, 200])
def test_stop_and_no_live_summary(monkeypatch, code):
    clock = [0.0]
    calls = []

    class Clock:
        @staticmethod
        def now(tz):
            return at(1, 59).replace(second=30) + timedelta(seconds=clock[0])

    monkeypatch.setattr(op, "datetime", Clock)
    monkeypatch.setattr(op, "monotonic", lambda: clock[0])
    monkeypatch.setattr(op, "sleep", lambda dt: clock.__setitem__(0, clock[0] + dt))
    monkeypatch.setattr(op.repository, "acquire", lambda db: None)
    monkeypatch.setattr(op.repository, "reserve", lambda db, ep, t: 1)

    def finish(db, attempt, result, summary, service, detection, *, local):
        assert (local is not None) == (detection is not None)
        assert summary is None

    monkeypatch.setattr(op.repository, "finish", finish)

    def fetch(client, endpoint, key):
        calls.append((endpoint, clock[0]))
        return Result("empty" if code == 200 else "http_error", Clock.now(UTC), 1, code)

    monkeypatch.setattr(op, "fetch", fetch)
    assert op.collect(None, None, "fake", True) == (0 if code == 200 else 78)
    data = json.loads(op.impact.PATH.read_text())
    assert (data["groups"] == []) if code == 200 else (data == {})
    assert calls == (
        [("Train", 0), ("TrainInformation", 7.5), ("Train", 15)] if code == 200 else [("Train", 0)]
    )


def test_detection_reaches_notifier(monkeypatch):
    clock = [0.0]
    updates = []

    class Clock:
        @staticmethod
        def now(tz):
            return at(1, 59).replace(second=30) + timedelta(seconds=clock[0])

    monkeypatch.setattr(op, "datetime", Clock)
    monkeypatch.setattr(op, "monotonic", lambda: clock[0])
    monkeypatch.setattr(op, "sleep", lambda dt: clock.__setitem__(0, clock[0] + dt))
    monkeypatch.setattr(op.repository, "acquire", lambda db: None)
    monkeypatch.setattr(op.repository, "reserve", lambda db, ep, t: 1)
    monkeypatch.setattr(op.repository, "finish", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        op, "fetch", lambda client, ep, key: Result("empty", Clock.now(UTC), 1, 200)
    )
    notifier = SimpleNamespace(update=lambda *args: updates.append(args), gap=lambda: None)
    assert op.collect(None, None, "fake", True, notifier) == 0
    assert [args[:2] for args in updates] == [(0, None), (0, None)]
