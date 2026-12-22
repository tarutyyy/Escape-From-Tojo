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
    alert.update(1, 300, AT)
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
