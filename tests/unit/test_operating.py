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


@pytest.mark.parametrize("visible", [True, False])
def test_detection_reaches_notifier(monkeypatch, visible):
    clock = [0.0]
    updates = []
    gaps = []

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

    def fetch(client, endpoint, key):
        now = Clock.now(UTC)
        row = {
            "owl:sameAs": "fake",
            "odpt:railway": "odpt.Railway:Tobu.Tojo",
            "odpt:fromStation": "fake",
            "odpt:delay": 400,
            "dc:date": (now - timedelta(seconds=5)).isoformat(),
            "dct:valid": (now + timedelta(minutes=5)).isoformat(),
        }
        if endpoint != op.TRAIN or not visible:
            return Result("empty", now, 1, 200)
        return Result("ok", now, 1, 200, payload=[row])

    monkeypatch.setattr(op, "fetch", fetch)
    trains, notices = [], []
    notifier = SimpleNamespace(
        update=lambda *args: updates.append(args),
        gap=lambda: gaps.append(1),
        trains=lambda *args: trains.append(args),
        notice=lambda *args: notices.append(args),
    )
    assert op.collect(None, None, "fake", True, notifier) == 0
    assert [args[:2] for args in updates] == ([(0, None), (1, 400)] if visible else [])
    assert len(gaps) == (0 if visible else 2)  # no train is unknown, not recovered
    assert len(trains) == 2 and all("passages" in snapshot for _, snapshot in trains)
    assert [label for _, label in notices] == [None]


def test_live_messages_match_the_offline_replay(monkeypatch):
    """Drive the real loop with synthetic trains, then replay what it stored."""
    from tojo.collector import notify
    from tojo.reporter.route import simulate

    clock = [0.0]
    begin = datetime(2026, 12, 17, 8, 0, tzinfo=op.JST)
    codes = ["odpt.Station:Tobu.Tojo." + code for code in op.impact.STATIONS]
    offsets = {15: 0, 12: 8, 10: 12, 1: 27}
    stored, sent = [], []

    class Clock:
        @staticmethod
        def now(tz):
            return (begin + timedelta(seconds=clock[0])).astimezone(tz)

    def finish(db, attempt, result, summary, service, detection, *, local):
        if local:
            stored.append({"time": result.finished, **local})
        elif service:
            stored.append({"time": result.finished, "label": service[6]})

    def fetch(client, endpoint, key):
        now = Clock.now(UTC)
        minute = clock[0] / 60
        if minute >= 150:
            return Result("http_error", now, 1, 403)
        base = {
            "odpt:railway": "odpt.Railway:Tobu.Tojo",
            "dc:date": (now - timedelta(seconds=5)).isoformat(),
            "dct:valid": (now + timedelta(minutes=5)).isoformat(),
        }
        if endpoint == op.INFO:
            text = {"ja": "平常どおり運転しています。"}
            return Result("ok", now, 1, 200, payload=[{**base, "odpt:trainInformationText": text}])
        rows = []
        for start in range(0, 150, 4):
            age = minute - start
            if 0 <= age < 29:
                node = next(n for n in (1, 10, 12, 15) if age >= offsets[n])
                late = node == 1 and 50 <= minute < 90
                rows.append(
                    {
                        **base,
                        "owl:sameAs": f"fake-{start}",
                        "odpt:fromStation": codes[node],
                        "odpt:toStation": codes[node - 1],
                        "odpt:railDirection": "odpt.RailDirection:Inbound",
                        "odpt:delay": 900 if late else 0,
                    }
                )
        return Result("ok", now, 1, 200, payload=rows)

    monkeypatch.setattr(op, "datetime", Clock)
    monkeypatch.setattr(op, "monotonic", lambda: clock[0])
    monkeypatch.setattr(op, "sleep", lambda dt: clock.__setitem__(0, clock[0] + dt))
    monkeypatch.setattr(op.repository, "acquire", lambda db: None)
    monkeypatch.setattr(op.repository, "reserve", lambda db, ep, t: 1)
    monkeypatch.setattr(op.repository, "finish", finish)
    monkeypatch.setattr(op, "fetch", fetch)
    notifier = notify.Notifier(SimpleNamespace(send=sent.append))
    assert op.collect(None, None, "fake", True, notifier) == 78
    assert len(sent) == 2
    assert sent[0].startswith("和光市→池袋で約15分余計にかかっています。和光市で有楽町線")
    assert sent[1] == "和光市→池袋はほぼ普段どおりに戻りました"
    trains = [r for r in stored if "passages" in r]
    infos = [r for r in stored if "label" in r]
    assert infos and [m for _, m in simulate(trains, infos)[1]] == sent
