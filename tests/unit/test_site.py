import sqlite3
from datetime import datetime, timedelta

import httpx
import pytest

from tojo.notice import classify
from tojo.reporter.compare import difference, first
from tojo.site import JST, extract, poll, sample

NOW = datetime(2026, 12, 18, 14, tzinfo=JST)
LINE = "<line>東上本線</line><description>平常通り</description>"
OTHER = "<line>越生線</line><description>遅れが出ています。</description>"


def xml(body):
    return f"<rsp><info>{body}</info></rsp>".encode()


def test_target():
    assert extract(xml(OTHER + LINE)) == extract(xml(LINE))
    assert extract(xml(LINE))["label"] == "平常運転"


@pytest.mark.parametrize("body", [OTHER, LINE * 2, LINE.replace("平常通り", ""), LINE + "<line/>"])
def test_bad(body):
    with pytest.raises(ValueError):
        extract(xml(body))


def test_notice():
    assert classify("降雪で遅れが出る場合があります。") == "予告"
    assert classify("遅れはありません") == "平常運転"
    assert "遅延の案内" in classify("運転を再開しました。遅れが出ています。")
    assert set(classify("明日は降雪予報。運転を見合わせています。").split(" / ")) == {
        "予告",
        "運転見合わせの案内",
    }


def test_poll():
    def reply(request):
        assert request.url.params["dt"] == str(int(NOW.timestamp()) * 1000)
        return httpx.Response(200, content=xml(LINE))

    with (
        sqlite3.connect(":memory:") as db,
        httpx.Client(transport=httpx.MockTransport(reply)) as client,
    ):
        db.execute("create table site(tick integer primary key,payload text)")
        assert poll(db, client, NOW)["outcome"] == "ok"
        assert poll(db, client, NOW) is None
        assert poll(db, client, NOW.replace(hour=3)) is None
        assert "description" not in db.execute("select payload from site").fetchone()[0]


def test_cache():
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, headers={"Age": "301", "Cache-Control": "max-age=300"}, content=xml(LINE)
            )
        )
    ) as client:
        assert sample(client, 0)["outcome"] == "stale"


def test_comparison():
    def train(sec, delay):
        return {
            "api": "Train",
            "delay": delay,
            "time": NOW + timedelta(seconds=sec),
            "outcome": "ok",
        }

    rows = [train(0, 120), train(15, 180), train(60, 240)]
    args = (NOW, NOW + timedelta(minutes=2), 180)
    a = first(rows, *args)[0]
    b = first(rows, *args, True)[0]
    assert a[1] == rows[1]["time"]
    assert b[1] == rows[2]["time"]
    assert "順序不明" in difference(a, b)
    assert "左が先" in difference(a, (a[1], b[1]))
    assert first(rows[::2], *args)[0][0] is None
    assert first([rows[0], dict(rows[1], outcome="timeout"), train(20, 240)], *args)[0][0] is None


def test_pause_survives_restart(tmp_path, monkeypatch):
    from tojo import site

    monkeypatch.setattr("sys.argv", ["site", "once", "--db", str(tmp_path / "site.sqlite")])
    monkeypatch.setattr(
        site, "poll", lambda *_: {"time": "t", "outcome": "http_error", "status": 429}
    )
    assert site.main() == 78
    monkeypatch.setattr(site, "poll", lambda *_: 1 / 0)
    assert site.main() == 78
