import io
import json
from datetime import UTC, datetime, timedelta

from tojo.collector.impact import NAMES
from tojo.collector.route import Route
from tojo.reporter import route

T0 = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
NODES = (15, 12, 10, 1)


def test_station_numbers():
    assert [NAMES[i] for i in (15, 12, 10, 0)] == ["みずほ台", "朝霞台", "和光市", "池袋"]


def rows(delay, minutes, stopped=lambda m, node: False, visible=lambda m: True):
    """One train passes every node each 4 minutes; delay(minute, node) in minutes."""
    out = []
    for s in range(0, minutes * 60, 15):
        m = s / 60
        passages = [
            [-1, n, int(delay(m, n) * 60), 1] for n in NODES if s % 240 == 0 and not stopped(m, n)
        ]
        groups = [[-1, n, n - 1, 1, 0, 0, 0, 0] for n in (14, 13, 11, 8)] if visible(m) else []
        at = (T0 + timedelta(seconds=s)).isoformat()
        out.append({"api": "Train", "time": at, "passages": passages, "groups": groups})
    return io.StringIO("\n".join(map(json.dumps, out)))


def replay(trains, infos=()):
    return route.simulate(trains, infos)[0].watches


def run(*args, **kw):
    return [w.episodes for w in replay(route.load(rows(*args, **kw))[0])]


def last(low, high, value):
    """Extra delay picked up only between 和光市 and 池袋."""
    return lambda m, node: value if node == 1 and low <= m < high else 0


def test_normal_service_and_one_late_train():
    assert run(lambda m, n: 0, 120) == [[], [], []]
    assert run(last(40, 44, 30), 120) == [[], [], []]


def test_delay_inherited_from_upstream_is_not_a_reason_to_change():
    assert run(lambda m, n: 25, 120) == [[], [], []]


def test_loss_in_last_section_only():
    first, second, third = run(last(30, 70, 15), 140)
    assert first == second == []
    assert len(third) == 1 and third[0].cleared and third[0].peak == 15


def test_consecutive_incidents_are_separate_despite_a_residual_delay():
    windows = ((30, 60), (100, 130), (170, 200))

    def delay(m, node):
        return (15 if any(a <= m < b for a, b in windows) else 4) if node == 1 else 0

    third = run(delay, 260)[2]
    assert len(third) == 3 and all(e.cleared for e in third)


def test_stoppage_is_detected_without_any_reported_delay():
    third = run(lambda m, n: 0, 120, stopped=lambda m, n: n == 1 and 30 <= m < 70)[2]
    assert len(third) == 1 and third[0].cleared
    # Last exit at 28 min leaves the 16 min entry due at 31: 5 grace + 10 lost + 3 to confirm.
    assert third[0].start == T0 + timedelta(minutes=49)


OFFSET = {15: 0, 12: 8, 10: 12, 1: 27}


def service(departures, minutes, late=lambda d: 0):
    """Trains that take the usual time between nodes, each keeping its initial delay."""
    out = []
    for s in range(0, minutes * 60, 15):
        m = s / 60
        passages, groups = [], []
        for d in departures:
            a = m - d
            passages += [[-1, n, late(d) * 60, 1] for n, o in OFFSET.items() if a == o]
            if 0 <= a < 27:
                node = next(n for n in (10, 12, 15) if a >= OFFSET[n])
                groups.append([-1, node, node - 1, 1, 0, 0, 0, 0])
        at = (T0 + timedelta(seconds=s)).isoformat()
        out.append({"api": "Train", "time": at, "passages": passages, "groups": groups})
    return replay(out_rows(out))


def out_rows(out):
    return route.load(io.StringIO("\n".join(map(json.dumps, out))))[0]


def test_gap_from_upstream_or_sparse_service_is_not_a_stoppage():
    resumed = [*range(0, 40, 5), *range(80, 140, 5)]
    assert not any(w.episodes for w in service(resumed, 170))
    assert not any(w.episodes for w in service(range(0, 140, 20), 170))


def test_no_visible_train_is_unknown():
    gone = {"stopped": lambda m, n: m >= 60, "visible": lambda m: m < 60}
    assert run(lambda m, n: 0, 180, **gone) == [[], [], []]
    third = run(last(30, 400, 15), 180, **gone)[2]
    assert len(third) == 1 and not third[0].cleared
    watch = replay(route.load(rows(last(30, 400, 15), 180, **gone))[0])[2]
    late = T0 + timedelta(minutes=120)
    assert route.coverage(watch, late, late + timedelta(minutes=30)) == "すべて不明"


def test_upstream_delay_changing_quickly_is_not_a_loss_here():
    for step in (4, 7, 10):
        watches = service(range(0, 160, step), 190, lambda d: 14 if 40 <= d < 90 else 0)
        assert not any(w.episodes for w in watches)
        assert max(x for w in watches for _, x in w.losses) < 1


def test_suspension_without_visible_trains_is_reported():
    def infos(label, end=90):
        return [
            {"time": T0 + timedelta(minutes=m), "label": label if m < end else "平常運転"}
            for m in range(120)
        ]

    def stops(label, **kw):
        trains, _ = route.load(rows(lambda m, n: 0, 120, **kw))
        return route.simulate(trains, infos(label))

    gone = {"stopped": lambda m, n: m >= 30, "visible": lambda m: m < 30}
    label = "予告 / 運転見合わせの案内"
    result, sent = stops(label, **gone)
    (stop,) = result.stops
    assert len(stop.sections) == 3
    assert stop.start - T0 == timedelta(minutes=43)  # last seen before 30, dark at 40, confirmed
    assert stop.end - T0 == timedelta(minutes=95)
    assert "確認できません" in sent[0][1] and "発表がなくなりました" in sent[1][1]
    assert stops("遅延の案内", **gone)[1] == []

    seen = {"stopped": lambda m, n: 30 <= m < 56, "visible": lambda m: not 30 <= m < 56}
    assert [(s.start, s.end) for s in stops(label, **seen)[0].stops] == [(stop.start, stop.end)]
    assert stops(label)[1] == []


def test_missing_notice_changes_nothing_and_a_short_outage_keeps_the_episode():
    live = Route()
    for m in range(14):
        live.notice(T0 + timedelta(minutes=m), "運転見合わせの案内")
    assert live.stop and live.notice(T0 + timedelta(minutes=14), None) == []
    trains, _ = route.load(rows(last(30, 90, 15), 140))
    cut = [r for r in trains if not 60 <= (r["time"] - T0) / timedelta(minutes=1) < 70]
    watch = replay(cut)[2]
    assert len(watch.episodes) == 1 and watch.episodes[0].cleared


def test_live_process_keeps_no_history():
    live = Route()
    sent = []
    for r in route.load(rows(last(30, 70, 15), 140))[0]:
        sent += live.trains(r["time"], r["passages"], r["groups"])
    assert len(sent) == 2 and "和光市で有楽町線・副都心線" in sent[0]
    assert not any(w.losses or w.unknown or w.ends or w.episodes for w in live.watches)


def test_outbound_trains_are_ignored():
    trains, _ = route.load(rows(last(30, 70, 15), 140))
    for r in trains:
        for row in r["passages"] + r["groups"]:
            row[0] = 1
    assert route.simulate(trains)[1] == []


def test_report(capsys):
    assert route.main([], rows(last(30, 70, 15), 140)) == 0
    assert "2026-12-25 1" in capsys.readouterr().out
    trains, _ = route.load(rows(last(30, 70, 15), 140))
    watches = replay(trains)
    at = trains[0]["time"] + timedelta(minutes=50)
    route.official(watches, [{"time": at, "label": "判定保留"}, {"time": at, "label": "平常運転"}])
    text = capsys.readouterr().out
    assert "判定保留×1" in text and "和光市→池袋 最大15分(" in text and "不明0%" in text
    route.timeline(watches)
    text = capsys.readouterr().out
    assert "に通知" in text and " 15" in text
    route.sensitivity(trains, route.SECTIONS)
    text = capsys.readouterr().out
    assert "15分以上: みずほ台→朝霞台 0件 / 朝霞台→和光市 0件 / 和光市→池袋 1件" in text
    assert route.main(["--limits", "20,30,20"], rows(last(30, 70, 15), 140)) == 0
    assert "2026-12-25 0" in capsys.readouterr().out
    assert route.main([], io.StringIO("")) == 1
