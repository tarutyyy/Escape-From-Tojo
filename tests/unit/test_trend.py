from datetime import datetime, timedelta

import pytest

from tojo.reporter.trend import (
    JST,
    Point,
    classify,
    example,
    main,
    report,
    sections,
    series,
    station_report,
)

END = datetime(2026, 12, 24, 12, tzinfo=JST)
ZERO = Point(0, 0, 10)
LATE = Point(600, 6, 10)


@pytest.mark.parametrize(
    ("first", "last", "verdict"),
    [
        (ZERO, LATE, "拡大傾向"),
        (LATE, ZERO, "回復傾向"),
        (LATE, LATE, "横ばい"),
        (ZERO, Point(119, 0, 10), "横ばい"),
        (ZERO, Point(120, 0, 10), "拡大傾向"),
        (Point(360, 1, 10), Point(360, 3, 10), "拡大傾向"),
        (Point(360, 6, 10), Point(600, 1, 10), "判定保留（指標が逆方向）"),
    ],
)
def test_compare(first, last, verdict):
    assert classify([first] * 10 + [last] * 10) == verdict


def test_missing_never_means_recovered():
    for recent in [[None] * 15, [ZERO] * 12 + [None] * 3, [ZERO] * 5 + [None] * 5 + [ZERO] * 5]:
        assert "判定保留" in classify([LATE] * 15 + recent)
    lines = report(list(example(END, 15))[:-2], END, 15)
    assert "取得途絶" in lines[2]
    assert "履歴なし" in report([], END, 15)[1]


def test_scope_and_duplicate_generations():
    records = list(example(END, 15))
    up, down = series(records, END, 15).values()
    assert classify(up) == "拡大傾向"
    assert classify(down) == "横ばい"
    selected = series(records, END, 15, origin="朝霞台", destination="池袋")
    assert list(selected.values()) == [up]
    station = next(iter(series(records, END, 15, station="朝霞台", direction=-1).values()))
    assert station[-1] == Point(360, 1, 2)
    assert up[-1] == Point(480, 2, 3)
    cached = [(t, records[0][1]) for t, _ in records]
    for values in series(cached, END, 15).values():
        assert sum(v is not None for v in values) == 1
        assert "判定保留" in classify(values)


def test_no_future_and_gap():
    records = list(example(END, 5))
    rows = records[:6] + records[7:] + [(END + timedelta(seconds=1), records[0][1])]
    up, _ = series(rows, END, 5).values()
    assert up[6] is None and up[-1].maximum == 480


def test_demo(capsys):
    main(
        [
            "--demo",
            "--by-minute",
            "--station",
            "朝霞台",
            "--direction",
            "上り",
            "--at",
            "2026-12-24T12:00",
            "--detail",
        ]
    )
    text = capsys.readouterr().out
    assert "拡大傾向" in text and "下り" not in text and "12:00:00　360秒" in text


def test_station_comparison(capsys):
    main(["--demo", "--station", "朝霞台", "--direction", "上り"])
    text = capsys.readouterr().out
    assert "拡大傾向" in text and "下り" not in text and "5本 遅延中央値6.0分" in text
    records = list(example(END, 5))
    for _, data in records:
        data["passages"][0][2] = 360 if data["passages"][0][2] == 60 else 0
    records[-5][1]["passages"][0][3] = 2
    lines = station_report(records, END, 5, station="朝霞台")
    assert "回復傾向" in lines[1] and "6本" in lines[3] and "観測なし" in lines[4]


def test_passage_missing_and_old_history():
    records = list(example(END, 15))

    def verdict(rows):
        return station_report(rows, END, 15, station="朝霞台")[1]

    assert "本数不足" in verdict(records[-9:])
    assert "取得途絶" in verdict(records[:-2])
    assert "空白" in verdict(records[:-7] + records[-2:])
    for _, data in records[-16:]:
        data["passages"] = []
    assert "直近の通過なし" in verdict(records)
    del records[-1][1]["passages"]
    assert "通過履歴なし" in verdict(records)


def test_sections_work_with_old_history():
    records = list(example(END, 15))
    for _, data in records:
        del data["passages"]
    lines = sections(records, END, 15)
    assert len(lines) == 2 + 14 * 3
    assert any("志木→和光市　拡大傾向" in line for line in lines)
    assert any("和光市→志木　横ばい" in line for line in lines)
    assert any("寄居→小川町　判定保留" in line for line in lines)
