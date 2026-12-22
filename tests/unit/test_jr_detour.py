import httpx
import pytest

from tojo import detour
from tojo.timetable import jr_detour as jr


def paper(
    origin="川越",
    dest="池袋",
    starts=("0950", "0955", "", "0954"),
    ends=("1050", "1045", "1040", "1030"),
):
    rows = [
        ("列車番号", "", "A", "B", "C", "D"),
        ("運転日", "", "全日", "平日", "全日", "時変"),
        (origin, "発", *starts),
        (dest, "発", *ends),
    ]
    return (
        '<table class="paper_table">'
        + "".join(
            "<tr><th><span>"
            + name
            + "</span></th><th>"
            + label
            + "</th>"
            + "".join(f"<td>{v}</td>" for v in values)
            + "</tr>"
            for name, label, *values in rows
        )
        + "</table>"
    )


def test_later_fast_train_and_calendar():
    rides = jr.rides(paper(), "平日", "川越", "池袋")
    assert [r.number for r in rides] == ["A", "B"]
    assert jr.journey([rides], jr.minute("09:45"), 5, 0)[0].number == "B"
    assert not jr.journey([rides], jr.minute("09:51"), 5, 0)
    assert [r.number for r in jr.rides(paper(), "土休日", "川越", "池袋")] == ["A"]


def test_midnight_and_transfer():
    first = jr.rides(
        paper(starts=("2350", "", "", ""), ends=("0001", "", "", "")), "平日", "川越", "池袋"
    )
    second = [jr.Ride("E", "池袋", "乙", 1446, 1460)]
    assert jr.clock(first[0].end) == "翌00:01"
    assert jr.journey([first, second], 1425, 5, 5) == first + second
    assert not jr.journey([first, second], 1425, 5, 6)


@pytest.mark.parametrize("html", ["", paper(ends=("1050",)), paper(ends=("┐", "", "", ""))])
def test_invalid_or_unusable(html):
    with pytest.raises(ValueError):
        jr.rides(html, "平日", "川越", "池袋")


def test_station_link():
    def handle(request):
        if request.url.path.endswith("list0525.html"):
            return httpx.Response(200, text='<a href="../2701/timetable-v/628u2.html">休日</a>')
        assert request.url.path == "/2701/timetable-v/628u2.html"
        return httpx.Response(200, text="data")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert jr.fetch(client, "埼京線", "土休日")[1] == "data"
        with pytest.raises(ValueError):
            jr.fetch(client, "埼京線", "平日")


def test_cli(monkeypatch, capsys):
    def fetch(client, line, day):
        if line == "武蔵野線":
            return jr.BASE + "/2701/a", paper(
                "北朝霞", "武蔵浦和", starts=("0930", "", "", ""), ends=("0940", "", "", "")
            )
        return jr.BASE + "/2701/b", paper("武蔵浦和")

    monkeypatch.setattr(jr, "fetch", fetch)
    detour.main(
        [
            "timetable",
            "--day",
            "平日",
            "--from",
            "朝霞台",
            "--depart",
            "09:25",
            "--walk",
            "5",
            "--transfer",
            "10",
            "--tojo",
            "30",
            "--resume",
            "50",
        ]
    )
    out = capsys.readouterr().out
    assert "乗換10分、待ち5分" in out
    assert "池袋まで約80分" in out
    assert "東上線を待つ" in out


@pytest.mark.parametrize("args", ["--depart 24:60", "--walk -1", "--resume 30", "--from 朝霞台"])
def test_invalid_inputs(args):
    with pytest.raises(SystemExit) as exc:
        jr.main(
            ["--day", "平日", "--from", "川越", "--depart", "10:00", "--walk", "5"] + args.split()
        )
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("stamp", "day"),
    [
        ("2026-12-22T15:01:00+00:00", "平日"),
        ("2026-12-30T01:00:00+00:00", "土休日"),
        ("2027-01-11T01:00:00+00:00", "土休日"),
        ("2027-01-16T01:00:00+00:00", "土休日"),
        ("2027-01-17T16:00:00+00:00", "土休日"),
    ],
)
def test_notice_day(monkeypatch, stamp, day):
    from datetime import datetime

    from tojo.collector import detour_notice

    def fetch(client, line, kind):
        assert kind == day
        return jr.BASE + "/2701/a", paper()

    monkeypatch.setattr(jr, "fetch", fetch)
    result = detour_notice.alternatives(datetime.fromisoformat(stamp))
    assert "接続なし" in result
    if stamp.startswith("2026-12-22"):
        assert "翌00:02" in result


@pytest.mark.parametrize("missing", [False, True])
def test_notice_routes(monkeypatch, missing):
    from datetime import datetime

    from tojo.collector import detour_notice

    def fetch(client, line, kind):
        if line == "武蔵野線" and missing:
            raise httpx.ReadTimeout("offline")
        return jr.BASE + "/2701/a", line

    def options(line, day, origin, dest):
        start, end = {"川越": (570, 630), "北朝霞": (575, 590), "武蔵浦和": (596, 620)}[origin]
        return [jr.Ride("A", origin, dest, start, end)]

    monkeypatch.setattr(jr, "fetch", fetch)
    monkeypatch.setattr(jr, "rides", options)
    out = detour_notice.alternatives(datetime.fromisoformat("2026-12-23T00:24:20+00:00"))
    assert "09:25出発" in out and "池袋 10:30頃（約65分）" in out
    if missing:
        assert "朝霞台：時刻表を確認できません" in out
    else:
        assert "09:56発" in out and "池袋 10:20頃（約55分）" in out
