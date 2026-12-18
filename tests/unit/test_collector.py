from datetime import UTC, datetime, timedelta

import httpx
import pytest

from tojo.collector import scheduler
from tojo.collector.__main__ import poll
from tojo.collector.client import fetch
from tojo.collector.observer import observe
from tojo.collector.schemas import RAILWAY, TRAIN
from tojo.collector.status import describe

NOW = datetime(2026, 12, 16, tzinfo=UTC)
ROW = {
    "odpt:railway": RAILWAY,
    "dc:date": NOW.isoformat(),
    "dct:valid": (NOW + timedelta(minutes=5)).isoformat(),
    "owl:sameAs": "one",
    "odpt:fromStation": "A",
    "odpt:delay": 60,
}


def test_comparison():
    second = ROW | {"owl:sameAs": "two", "odpt:delay": 0}
    previous = observe(TRAIN, [ROW, second], NOW).fingerprint()
    changed_time = ROW | {"dc:date": (NOW - timedelta(seconds=5)).isoformat()}
    assert observe(TRAIN, [second, changed_time], NOW).summary(previous)[-1] is False
    moved = ROW | {"odpt:toStation": "B"}
    assert observe(TRAIN, [second, moved], NOW).summary(previous)[-1] is True
    assert observe(TRAIN, [ROW], NOW).summary(None)[-1] is None


@pytest.mark.parametrize(
    "bad",
    [
        {"odpt:delay": None},
        {"odpt:delay": True},
        {"odpt:delay": -1},
        {"dc:date": "2026-12-16T00:00:00"},
        {"odpt:railway": "Other"},
        {"dct:valid": "invalid"},
    ],
)
def test_invalid_rows(bad):
    sample = observe(TRAIN, [ROW | bad], NOW)
    assert "判定不能" in describe(TRAIN, sample, NOW)
    assert sample.fingerprint() is None


def test_expiration_and_duplicates():
    expired = ROW | {"dct:valid": NOW.isoformat()}
    sample = observe(TRAIN, [ROW, expired], NOW)
    assert sample.summary(None)[:3] == (2, 1, 1)
    assert sample.fingerprint() is None
    assert "最大60秒" in describe(TRAIN, sample, NOW)
    assert "判定不能" in describe(TRAIN, sample, NOW + timedelta(minutes=5))
    assert not observe(TRAIN, [ROW, ROW], NOW).rows


@pytest.mark.parametrize(
    ("body", "outcome"),
    [(b"[]", "empty"), (b"{}", "invalid"), (b"[1]", "invalid"), (b"broken", "invalid")],
)
def test_body(body, outcome, capsys):
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    ) as c:
        assert poll(c, TRAIN, "private").outcome == outcome
    output = capsys.readouterr().out
    assert "判定不能" in output and "private" not in output


def test_rate_limit():
    def respond(request):
        assert request.url.params["odpt:railway"] == RAILWAY
        assert request.url.params["acl:consumerKey"] == "secret"
        return httpx.Response(
            429, headers={"Retry-After": "100", "X-RateLimit-Remaining-Day": "1000"}
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as c:
        result = fetch(c, TRAIN, "secret")
    assert result.remaining == (None, None, 1000)
    assert scheduler.pause(result, 1) == 100
    result.status = 401
    with pytest.raises(SystemExit):
        scheduler.pause(result, 1)


def test_timeout(capsys):
    def fail(request):
        raise httpx.ReadTimeout(str(request.url))

    with httpx.Client(transport=httpx.MockTransport(fail)) as c:
        assert poll(c, TRAIN, "secret").outcome == "timeout"
    assert "secret" not in capsys.readouterr().out


def test_missed_slots(monkeypatch):
    times = iter([0, 0, 1.2, 1.2, 1.2, 1.5])
    monkeypatch.setattr(scheduler, "monotonic", lambda: next(times))
    monkeypatch.setattr(scheduler, "sleep", lambda _: None)
    previous = {TRAIN: 1, "TrainInformation": 1}
    assert [name for name, _ in scheduler.slots(1, 2, previous)] == [TRAIN, "TrainInformation"]
    assert not previous


def test_live_once(monkeypatch, capsys):
    from tojo.collector import __main__ as app
    from tojo.collector.demo import simulation

    class Clock:
        now = staticmethod(lambda tz: NOW)
        fromisoformat = datetime.fromisoformat

    monkeypatch.setattr(app, "datetime", Clock)
    monkeypatch.setenv("ODPT_CHALLENGE_API_KEY", "private")
    client = httpx.Client(transport=simulation())
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client)
    assert app.live() == 0
    output = capsys.readouterr().out
    assert len(output.splitlines()) == 2
    assert "公式発表" in output and "遅延0本" in output and "private" not in output


def test_information_without_status():
    row = {
        "odpt:railway": RAILWAY,
        "dc:date": ROW["dc:date"],
        "dct:valid": ROW["dct:valid"],
        "odpt:trainInformationText": {"ja": "架空の案内"},
    }
    sample = observe("TrainInformation", [row], NOW)
    assert describe("TrainInformation", sample, NOW) == "公式発表 架空の案内"
    assert sample.fingerprint() == (("", "架空の案内"),)
    assert "判定不能" in describe("TrainInformation", sample, NOW + timedelta(minutes=5))


def test_experiment_common_trains_only():
    from tojo.collector.observer import compare_trains
    from tojo.collector.schemas import Train

    first = Train.model_validate(ROW)
    moved = first.model_copy(update={"destination": "B", "delay": 120})
    new_time = moved.model_copy(update={"generated": NOW + timedelta(seconds=60)})
    old = {"one": first, "leaving": first}
    assert compare_trains(old, {"one": moved, "entering": first}) == (1, 1, 1, 1)
    assert compare_trains(old, {"one": new_time}) == (1, 1, 0, 0)
    assert compare_trains(old, {"one": first}) == (0, 0, 0, 0)


def test_service_counts_and_unknown():
    from tojo.collector.status import service_record

    normal = ROW | {"owl:sameAs": "two", "odpt:delay": 0}
    bad = ROW | {"odpt:delay": None}
    data = service_record(TRAIN, observe(TRAIN, [ROW, normal, bad], NOW))
    assert data[:2] == (2, 1)
    assert data[4:6] == (1, 60)
    assert service_record(TRAIN, observe(TRAIN, [normal], NOW))[4:6] == (0, 0)
    assert service_record(TRAIN, observe(TRAIN, [bad], NOW))[4:6] == (None, None)


def test_service_notice_digest():
    from tojo.collector.status import service_record

    def notice(text, offset):
        data = ROW | {
            "odpt:trainInformationText": {"ja": text},
            "dc:date": (NOW - timedelta(seconds=offset)).isoformat(),
        }
        return service_record("TrainInformation", observe("TrainInformation", [data], NOW))

    first = notice("運転を再開しました。架空の案内A", 0)
    assert first[6] == "運転再開の案内"
    assert "架空" not in str(first)
    assert first[7] == notice("運転を再開しました。架空の案内A", 60)[7]
    assert first[7] != notice("運転を再開しました。架空の案内B", 0)[7]


def test_exclusion_counts():
    sample = observe(
        TRAIN,
        [
            ROW,
            ROW,
            ROW | {"odpt:delay": -1},
            ROW | {"dct:valid": NOW.isoformat()},
            ROW | {"odpt:railway": "other"},
            {},
        ],
        NOW,
    )
    assert sample.exclusions == {
        "duplicate": 2,
        "negative_delay": 1,
        "expired": 1,
        "other_railway": 1,
        "dct:valid/missing": 1,
    }
    assert sum(sample.exclusions.values()) == sample.total - len(sample.rows)
