from datetime import UTC, datetime, timedelta

from tojo.reporter.daily import quality, segments

T = datetime(2026, 12, 17, tzinfo=UTC)


def row(t, delay=600, expiry=120):
    return {
        "time": T + timedelta(seconds=t),
        "valid": T + timedelta(seconds=expiry),
        "api": "Train",
        "delay": delay,
        "usable": int(delay is not None),
    }


def test_threshold_crossing():
    runs = list(segments([row(0, 599), row(15), row(30, 300)], 15, T + timedelta(seconds=31)))
    assert runs[1][0] == "変化"
    assert runs[1][2:] == ("変化", T + timedelta(seconds=30))
    assert runs[-1][2] == "最新"


def test_missing_never_means_recovery():
    for rows in ([row(0), row(15, None), row(30)], [row(0), row(30)], [row(0, expiry=15), row(15)]):
        first, last = segments(rows, 15, T + timedelta(seconds=130))
        assert first[2] in ("観測断", "一部または全件の期限到来") and first[3] is None
        assert last[0] == first[2]
        assert last[2] == "以後不明"


def test_same_label_new_text():
    rows = [
        dict(row(t), api="TrainInformation", signature=s, label="遅延")
        for t, s in [(0, "a"), (30, "b")]
    ]
    assert len(list(segments(rows, 30, rows[-1]["time"]))) == 2


def test_weighted_exclusions(capsys):
    rows = [
        dict(row(0), outcome="ok", excluded=1, reasons=None, age=20),
        dict(row(15), outcome="ok", usable=7, excluded=1, reasons={"expired": 1}, age=10),
    ]
    quality(rows, 15)
    out = capsys.readouterr().out
    assert "2/10件 (20.00%)" in out and "未計測" in out and "expired" in out
