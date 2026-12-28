import io
import json
from datetime import UTC, datetime, timedelta

from tojo.reporter import accuracy

T0 = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)


def rows(state, minutes, infos=(), usable=lambda m: 20, skip=lambda s: False):
    """state(minute) -> (active, max); infos -> [(first minute, last minute)] of notices."""
    out = []
    for s in range(0, minutes * 60, 15):
        at, m = T0 + timedelta(seconds=s), s / 60
        if skip(s):
            continue
        active, delay = state(m)
        out.append(
            {
                "api": "Train",
                "time": at.isoformat(),
                "outcome": "ok",
                "generated": (at - timedelta(seconds=5)).isoformat(),
                "usable": usable(m),
                "excluded": 0,
                "active": active,
                "started": 0,
                "max": delay,
                "latency": None,
            }
        )
        if s % 30 == 0:
            label = "遅延の案内" if any(a <= m <= b for a, b in infos) else "平常運転"
            at += timedelta(seconds=7)
            out.append(
                {"api": "TrainInformation", "time": at.isoformat(), "outcome": "ok", "label": label}
            )
    return io.StringIO("\n".join(map(json.dumps, out)))


def run(*args, **kw):
    trains, infos = accuracy.load(rows(*args, **kw))
    alerts = accuracy.replay(trains)
    return alerts, accuracy.match(alerts, accuracy.notices(infos))


def late(start, end, delay=420):
    return lambda m: (1, delay) if start <= m < end else (0, None)


def test_lead_and_clear_time():
    alerts, states = run(late(10, 30), 60, [(20, 28)])
    assert [(a.start - T0, a.end - T0) for a in alerts] == [
        (timedelta(minutes=10), timedelta(minutes=35))
    ]
    assert states == [("発表前に通知", 607.0)]


def test_after_missed_and_unknown_start():
    assert run(late(22, 30), 60, [(20, 28)])[1] == [("発表後に通知", -113.0)]
    assert run(late(0, 0), 60, [(20, 28)])[1] == [("見逃し", None)]
    assert run(late(5, 30), 60, [(0, 28)])[1] == [("発表開始不明", None)]


def test_long_open_alert_is_not_counted_as_a_miss_or_lead():
    assert run(late(5, 80), 100, [(60, 70)])[1] == [("以前から通知中", None)]


def test_no_usable_train_never_clears():
    alerts, _ = run(late(10, 20), 40, usable=lambda m: 0 if m >= 20 else 20)
    assert len(alerts) == 1 and not alerts[0].cleared


def test_worsening_stays_in_one_alert():
    alerts, _ = run(lambda m: (1, 400) if m < 10 else (3, 1200), 20)
    assert len(alerts) == 1
    assert [at - T0 for at in alerts[0].worse] == [timedelta(minutes=10)]


def test_skipped_poll_restarts_quiet_time():
    alerts, _ = run(late(10, 20), 40, skip=lambda s: s == 23 * 60)
    assert alerts[0].end - T0 == timedelta(minutes=28, seconds=15)


def test_multi_threshold():
    trains, _ = accuracy.load(rows(lambda m: (2, 240), 5))
    assert len(accuracy.replay(trains, 360, 2)) == 1
    assert accuracy.replay(trains, 360, 3) == []


def test_report_runs(capsys):
    assert accuracy.main([], rows(late(10, 30), 60, [(20, 28)])) == 0
    text = capsys.readouterr().out
    assert "発表前に通知 先行+607秒" in text and "<- 現行" in text
    assert accuracy.main([], io.StringIO("")) == 1
