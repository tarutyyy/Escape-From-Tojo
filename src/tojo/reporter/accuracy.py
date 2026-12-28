"""Replay the line notification from stored detection counts and compare it with notices.

Input is JSON lines on stdin, produced by ``scripts/export-accuracy.sql``. The active count
and maximum delay are the values the live notifier received, so ``LineAlert`` is reused
unchanged. Restarts and polls skipped without a database row are not recorded, so actual
messages can differ. Whether Discord accepted a message is not known here either.

Official notices are late and human-written: a notification without one is "no notice",
not proof of a false alarm.
"""

import argparse
import itertools
import json
import statistics
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from tojo.collector.notify import HOLD, LineAlert
from tojo.reporter.replay import POSITIVE

JST = timezone(timedelta(hours=9))
LEAD = timedelta(minutes=30)
MERGE = timedelta(minutes=10)
GAP = timedelta(seconds=25)  # Train polls are 15 s apart; longer means a skipped poll
BREAK = timedelta(minutes=30)  # overnight stop: the live process exits and forgets its state
FEW = 5


@dataclass
class Alert:
    start: datetime
    active: int
    delay: int
    peak: int
    peak_at: datetime
    end: datetime | None = None  # last poll seen when never cleared
    cleared: bool = False
    blind: bool = False  # no usable train at some point in the quiet time before clearing


@dataclass
class Notice:
    start: datetime
    end: datetime
    known_start: bool  # a non-positive notice was observed shortly before


def load(stream):
    trains, infos = [], []
    for line in stream:
        if line.strip():
            row = json.loads(line)
            row["time"] = datetime.fromisoformat(row["time"]).astimezone(JST)
            if row.get("generated"):
                row["generated"] = datetime.fromisoformat(row["generated"])
            (trains if row["api"] == "Train" else infos).append(row)
    return sorted(trains, key=lambda r: r["time"]), sorted(infos, key=lambda r: r["time"])


def replay(trains, single=360, multi=2):
    """Feed stored counts to the live rule. Failed or skipped polls restart the quiet time."""
    rule = LineAlert(single)
    alerts = []
    current = prev = None
    quiet = []
    for row in trains:
        at = row["time"]
        if prev and at - prev > BREAK:
            rule, current = LineAlert(single), None
        elif prev and at - prev > GAP:
            rule.gap()
            quiet = []
        prev = at
        if row["active"] is None:
            rule.gap()
            quiet = []
            continue
        active, delay = row["active"], row["max"]
        if active:
            quiet = []
        else:
            quiet.append(row["usable"] or 0)
        # LineAlert fires on two trains; map another count onto that condition.
        message = rule.update(2 if active >= multi else min(active, 1), delay, at)
        if message and rule.alerting:
            current = Alert(at, active, delay, delay, at)
            alerts.append(current)
        elif message:
            current.end, current.cleared, current.blind = at, True, 0 in quiet
            current = None
        if current:
            current.end = at
            if delay and delay > current.peak:
                current.peak, current.peak_at = delay, at
    return alerts


def positive(row):
    """True/False for a notice, None when the category does not say either way."""
    label = row.get("label") or ""
    if any(word in label for word in POSITIVE):
        return True
    return False if label in ("平常運転", "予告", "運転再開の案内") else None


def notices(infos):
    spans = []
    last = None  # last row whose category was decisive
    for row in infos:
        state = positive(row)
        if state is None:
            continue
        at = row["time"]
        if state and spans and at - spans[-1].end <= MERGE:
            spans[-1].end = at
        elif state:
            known = last is not None and at - last["time"] <= timedelta(seconds=75)
            spans.append(Notice(at, at, known and positive(last) is False))
        last = row
    return spans


def supports(alert, notice):
    return alert.start <= notice.end and alert.end >= notice.start - LEAD


def match(alerts, episodes):
    """For each notice, the notification state when it appeared and seconds of lead."""
    result = []
    for notice in episodes:
        hits = [a for a in alerts if supports(a, notice)]
        if not hits:
            result.append(("見逃し", None))
            continue
        lead = (notice.start - hits[0].start).total_seconds()
        if not notice.known_start:
            result.append(("発表開始不明", None))
        elif lead > LEAD.total_seconds():
            # An alert already open for a long time says little about this incident.
            result.append(("以前から通知中", None))
        else:
            result.append(("発表前に通知" if lead > 0 else "発表後に通知", lead))
    return result


def quantiles(values, unit="秒"):
    if not values:
        return "-"
    values = sorted(values)
    p95 = values[min(len(values) - 1, int(0.95 * len(values)))]
    return f"中央値 {statistics.median(values):.0f}{unit} / p95 {p95:.0f}{unit} / 最大 {values[-1]:.0f}{unit}"


def hours(trains):
    steps = (b["time"] - a["time"] for a, b in itertools.pairwise(trains))
    return sum((min(s, GAP) for s in steps), timedelta()).total_seconds() / 3600


def quality(trains, infos):
    good = [r for r in trains if r["active"] is not None]
    usable = sum(r["usable"] or 0 for r in good)
    excluded = sum(r["excluded"] or 0 for r in good)
    blind = sum(not r["usable"] for r in good)
    skipped = sum(GAP < b["time"] - a["time"] <= BREAK for a, b in itertools.pairwise(trains))
    print("## 1. 観測の品質")
    print("列車位置", dict(Counter(r["outcome"] for r in trains)), f"/ 25秒超の空き {skipped}回")
    print(f"成功した取得で有効列車0本 {blind}回 / 除外 {excluded}/{usable + excluded}件")
    ages = [(r["time"] - r["generated"]).total_seconds() for r in good if r["generated"]]
    print("最新生成から受信まで:", quantiles(ages))
    print("運行情報の分類", dict(Counter(r.get("label") or "なし" for r in infos)))


def detection(trains):
    good = [r for r in trains if r["active"] is not None]
    latency = [r["latency"] for r in good if r["started"]]
    print("\n## 2. 列車単位の検知")
    print(f"検知 {sum(r['started'] for r in good)}本（{len(latency)}回の取得）")
    print("300秒到達から検知まで（取得ごとの最大）:", quantiles(latency))
    share = sum(r["active"] > 0 for r in good) / len(good) if good else 0
    print(f"判定中の列車がある時間の割合 {share:.1%}")


def clock(at):
    return at.strftime("%m-%d %H:%M:%S")


def notifications(alerts, episodes):
    print("\n## 3. 現行条件（2本以上または6分以上）の通知")
    for a in alerts:
        reason = "2本以上" if a.delay < 360 else "6分以上" if a.active < 2 else "両方"
        flags = []
        if not any(supports(a, n) for n in episodes):
            flags.append("発表なし")
        if a.cleared and any(n.start <= a.end - HOLD <= n.end for n in episodes):
            flags.append("発表中に解消通知")
        if a.blind:
            flags.append("列車0本のまま解消通知")
        if not a.cleared:
            flags.append("解消未確認")
        print(
            f"{clock(a.start)}〜{clock(a.end)} {(a.end - a.start).total_seconds() / 60:4.0f}分 "
            f"{reason} 開始{a.active}本/{a.delay}秒 最大{a.peak}秒"
            f"(+{(a.peak_at - a.start).total_seconds() / 60:.0f}分) {' '.join(flags)}"
        )
    again = sum(b.start - a.end <= LEAD for a, b in itertools.pairwise(alerts) if a.cleared)
    days = Counter((a.start - timedelta(hours=4)).date().isoformat() for a in alerts)
    worse = sum(a.peak >= 900 and a.peak >= 2 * a.delay for a in alerts)
    print("営業日別の発生通知", dict(days))
    print(f"解消後30分以内の再通知 {again}件 / 通知後に最大15分以上かつ2倍以上に悪化 {worse}件")


def official(alerts, episodes):
    print("\n## 4. 公式発表との照合")
    results = match(alerts, episodes)
    for n, (state, lead) in zip(episodes, results, strict=True):
        text = f" 先行{lead:+.0f}秒" if lead is not None else ""
        print(f"{clock(n.start)}〜{clock(n.end)} {state}{text}")
    print(dict(Counter(state for state, _ in results)))
    if len(episodes) < FEW:
        print(f"注意: 公式発表が{FEW}件未満です。割合や順位づけには使えません。")


def compare(trains, episodes):
    print("\n## 5. 通知条件の比較（列車単位の検知は現行のまま）")
    days = hours(trains) / 21.5  # 04:30-02:00
    print("単独 本数 | 通知/日 発表なし/日 | 見逃し 以前から通知中 | 先行中央値(秒)")
    for single in (360, 420, 600):
        for multi in (2, 3, 5):
            alerts = replay(trains, single, multi)
            results = match(alerts, episodes)
            states = Counter(state for state, _ in results)
            leads = [lead for _, lead in results if lead is not None]
            alone = sum(not any(supports(a, n) for n in episodes) for a in alerts)
            per = [f"{x / days:.1f}" if days else "-" for x in (len(alerts), alone)]
            middle = f"{statistics.median(leads):+.0f}" if leads else "-"
            mark = "  <- 現行" if (single, multi) == (360, 2) else ""
            print(
                f"{single // 60:>3}分 {multi:>3}本 | {per[0]:>7} {per[1]:>11} | "
                f"{states['見逃し']:>6} {states['以前から通知中']:>14} | {middle:>8}{mark}"
            )


def main(argv=None, stream=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--since", type=datetime.fromisoformat, help="ISO time with offset")
    p.add_argument("--until", type=datetime.fromisoformat, help="ISO time with offset")
    args = p.parse_args(argv)
    if any(t and t.tzinfo is None for t in (args.since, args.until)):
        p.error("times need an offset, e.g. 2026-12-22T00:00+09:00")
    trains, infos = (
        [
            r
            for r in rows
            if (not args.since or r["time"] >= args.since)
            and (not args.until or r["time"] < args.until)
        ]
        for rows in load(stream or sys.stdin)
    )
    if not any(r["active"] is not None for r in trains):
        print("検知結果の保存がありません")
        return 1
    print(f"{clock(trains[0]['time'])}〜{clock(trains[-1]['time'])} JST / {hours(trains):.1f}時間")
    episodes = notices(infos)
    alerts = replay(trains)
    quality(trains, infos)
    detection(trains)
    notifications(alerts, episodes)
    official(alerts, episodes)
    compare(trains, episodes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
