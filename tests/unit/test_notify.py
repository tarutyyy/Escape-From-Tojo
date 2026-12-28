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
    assert sender.send.call_count == 0  # logged for comparison, never sent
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
    notifier.update(0, None, AT + timedelta(minutes=17))
    for minute, delay in [(18, 360), (19, 0), (24, 0), (25, 360)]:
        notifier.update(int(bool(delay)), delay or None, AT + timedelta(minutes=minute))
    assert sender.send.call_count == 0
    logs = capsys.readouterr().out
    assert logs.count("420 clear") == 1
    report(logs.splitlines())
    output = capsys.readouterr().out
    assert "09:01:00      60" in output
    assert "両方=1 6分のみ(解消済み)=1 7分到達未確定=1" in output


@pytest.mark.parametrize(("live", "prefix"), [(True, ""), (False, "【デモ】")])
def test_discord_sends_only_route_messages(monkeypatch, live, prefix):
    requests = []

    def handler(request):
        requests.append((request.method, str(request.url), json.loads(request.content)["content"]))
        return httpx.Response(204)

    monkeypatch.setenv(notify.ENV, URL)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(notify.httpx, "Client", lambda **kwargs: client)
        notifier = notify.from_env(live)
        for minute in range(30):
            at = AT + timedelta(minutes=minute)
            notifier.update(3, 1200, at)
            notifier.notice(at, "運転見合わせの案内" if minute < 20 else "平常運転")
        notifier.close()

    assert [r[:2] for r in requests] == [("POST", URL)] * 2
    assert requests[0][2].startswith(prefix + "公式が運転見合わせを発表中で、みずほ台→朝霞台、")
    assert requests[1][2].startswith(prefix + "公式の運転見合わせの発表がなくなりました")
