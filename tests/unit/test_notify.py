import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from tojo.collector import notify

AT = datetime(2026, 12, 22, tzinfo=UTC)
URL = notify.PREFIX + "1/fake-token"


def test_one_message_per_state_change():
    alert = notify.LineAlert()
    assert alert.update(0, None, AT) is None
    assert "2本、最大約7分" in alert.update(2, 430, AT)
    assert alert.update(3, 600, AT) is None
    assert alert.update(0, None, AT) is None
    assert alert.update(1, 300, AT + timedelta(minutes=4)) is None  # quiet time restarts
    assert alert.update(0, None, AT + timedelta(minutes=5)) is None
    assert alert.update(0, None, AT + timedelta(minutes=9, seconds=59)) is None
    assert "なくなりました" in alert.update(0, None, AT + timedelta(minutes=10))
    assert alert.update(0, None, AT + timedelta(minutes=20)) is None


def test_gap_restarts_quiet_time():
    alert = notify.LineAlert()
    alert.update(1, 360, AT)
    alert.update(0, None, AT)
    alert.gap()
    assert alert.update(0, None, AT + timedelta(minutes=10)) is None


def test_send_in_background_with_label():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(204)

    sender = notify.Discord(URL, httpx.Client(transport=httpx.MockTransport(handler)), "【デモ】")
    sender.send("テスト")
    sender.close()
    assert seen == [{"content": "【デモ】テスト", "allowed_mentions": {"parse": []}}]


@pytest.mark.parametrize("failure", [httpx.Response(429), httpx.ConnectError("boom")])
def test_failure_is_logged_without_url(failure, capsys):
    def handler(request):
        if isinstance(failure, Exception):
            raise failure
        return failure

    sender = notify.Discord(URL, httpx.Client(transport=httpx.MockTransport(handler)))
    assert not sender.post("x")
    sender.close()
    output = capsys.readouterr().out
    assert "notify failed" in output and "fake-token" not in output


def test_from_env(monkeypatch, capsys):
    monkeypatch.delenv(notify.ENV, raising=False)
    assert notify.from_env(True) is None
    monkeypatch.setenv(notify.ENV, "https://example.com/secret")
    assert notify.from_env(True) is None
    assert "secret" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "active,delay,starts", [(1, 359, 0), (1, 360, 1), (1, 419, 1), (1, 420, 2), (2, 240, 2)]
)
def test_parallel_thresholds(active, delay, starts, capsys):
    from unittest.mock import Mock

    sender = Mock()
    notifier = notify.Notifier(sender)
    for i in range(2):
        notifier.update(active, delay, AT + timedelta(seconds=i))
    assert sender.send.call_count == int(starts > 0)
    assert capsys.readouterr().out.count(" start ") == starts


def test_comparison_and_recovery(capsys):
    from unittest.mock import Mock

    from tojo.reporter.alerts import report

    sender = Mock()
    notifier = notify.Notifier(sender)
    for minute, delay in [(0, 360), (1, 420), (2, 0), (6, 300), (7, 0)]:
        notifier.update(int(bool(delay)), delay or None, AT + timedelta(minutes=minute))
    notifier.gap()
    notifier.update(0, None, AT + timedelta(minutes=12))
    assert sender.send.call_count == 1
    notifier.update(0, None, AT + timedelta(minutes=17))
    assert sender.send.call_count == 2
    for minute, delay in [(18, 360), (19, 0), (24, 0), (25, 360)]:
        notifier.update(int(bool(delay)), delay or None, AT + timedelta(minutes=minute))
    assert sender.send.call_count == 5
    logs = capsys.readouterr().out
    assert logs.count("420 clear") == 1
    report(logs.splitlines())
    output = capsys.readouterr().out
    assert "09:01:00      60" in output
    assert "両方=1 6分のみ(解消済み)=1 7分到達未確定=1" in output


@pytest.mark.parametrize("live", [True, False])
def test_only_live_primary_start_adds_routes(monkeypatch, live):
    from unittest.mock import Mock

    lookup = Mock(return_value="池袋へのJR迂回候補")
    monkeypatch.setattr(notify, "alternatives", lookup)
    sent = []

    def handler(request):
        sent.append(json.loads(request.content)["content"])
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        notifier = notify.Notifier(notify.Discord(URL, client), live=live)
        for minute, delay in [(0, 300), (1, 360), (2, 420), (3, 0), (8, 0)]:
            notifier.update(int(bool(delay)), delay or None, AT + timedelta(minutes=minute))
        notifier.close()
    assert len(sent) == 2
    assert ("池袋" in sent[0]) == live
    assert "池袋" not in sent[1]
    if live:
        lookup.assert_called_once_with(AT + timedelta(minutes=1))
    else:
        lookup.assert_not_called()


@pytest.mark.parametrize("slow", [True, False])
def test_jr_failure_keeps_delay_and_clear(monkeypatch, slow):
    from threading import Event

    release = Event()
    delivered = Event()
    sent = []

    def lookup(at):
        if slow:
            release.wait(3)
        raise ValueError("sensitive")

    def handler(request):
        sent.append(json.loads(request.content)["content"])
        if len(sent) == 2:
            delivered.set()
        return httpx.Response(204)

    monkeypatch.setattr(notify, "alternatives", lookup)
    monkeypatch.setattr(notify, "DETOUR_TIMEOUT", 0.05)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        n = notify.Notifier(notify.Discord(URL, client), live=True)
        try:
            n.update(2, 300, AT)
            n.update(0, None, AT + timedelta(minutes=1))
            n.update(0, None, AT + timedelta(minutes=6))
            assert delivered.wait(2)
        finally:
            release.set()
            n.close()
    assert "2本" in sent[0] and "取得できません" in sent[0]
    assert "なくなりました" in sent[1]
