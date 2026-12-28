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


@pytest.mark.parametrize(("live", "prefix"), [(True, ""), (False, "【デモ】")])
def test_discord_only_sends_start_and_clear(monkeypatch, live, prefix):
    requests = []

    def handler(request):
        requests.append((request.method, str(request.url), json.loads(request.content)["content"]))
        return httpx.Response(204)

    monkeypatch.setenv(notify.ENV, URL)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(notify.httpx, "Client", lambda **kwargs: client)
        notifier = notify.from_env(live)
        for minute, delay in [(0, 300), (1, 360), (2, 420), (3, 0), (8, 0)]:
            notifier.update(int(bool(delay)), delay or None, AT + timedelta(minutes=minute))
        notifier.close()

    assert requests == [
        ("POST", URL, prefix + "東上線で遅延を検知しました（1本、最大約6分）"),
        ("POST", URL, prefix + "東上線で遅延を検知中の列車がなくなりました"),
    ]


def replay(steps, single=360):
    alert = notify.LineAlert(single)
    out = []
    for minute, delay in steps:
        at = AT + timedelta(minutes=minute)
        if alert.update(int(bool(delay)), delay or None, at):
            out.append((minute, alert.event))
    return out


def test_worsening_is_announced_once_per_step():
    steps = [(0, 360), (1, 899), (2, 900), (3, 1200), (4, 880), (5, 910), (6, 3700), (7, 4000)]
    assert replay(steps) == [(0, "start"), (2, "worse"), (6, "worse")]
    assert replay([(0, 1000), (1, 1100), (2, 1800)]) == [(0, "start"), (2, "worse")]


def test_later_incident_in_an_open_alert_is_announced():
    mild = [(m, 240) for m in range(2, 8)]
    assert replay([(0, 1000), *mild, (8, 950)]) == [(0, "start"), (8, "worse")]
    assert replay([(0, 1000), *mild[:4], (6, 950)]) == [(0, "start")]


def test_worsening_keeps_the_threshold_comparison(capsys):
    from unittest.mock import Mock

    from tojo.reporter.alerts import report

    sender = Mock()
    notifier = notify.Notifier(sender)
    for minute, delay in [(0, 360), (1, 420), (2, 900), (3, 0), (8, 0)]:
        notifier.update(int(bool(delay)), delay or None, AT + timedelta(minutes=minute))
    assert sender.send.call_count == 3
    report(capsys.readouterr().out.splitlines())
    output = capsys.readouterr().out
    assert "09:01:00      60" in output and "両方=1 " in output
