"""Replay stored inbound passages and show when みずほ台 → 池袋 would need another choice.

Input is JSON lines on stdin, produced by ``scripts/export-route.sql``. Nothing is sent.

The judgement is ``tojo.collector.route``, the same code the live notifier uses.
"""

import argparse
import json
import sys
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta

from tojo.collector.route import MINUTE, SECTIONS, Route
from tojo.reporter.accuracy import JST, LEAD, MERGE, clock, notices, quantiles


def load(stream):
    trains, infos = [], []
    for line in stream:
        if line.strip():
            row = json.loads(line)
            row["time"] = datetime.fromisoformat(row["time"]).astimezone(JST)
            (trains if row["api"] == "Train" else infos).append(row)
    return sorted(trains, key=lambda r: r["time"]), sorted(infos, key=lambda r: r["time"])


def simulate(trains, infos=(), sections=SECTIONS):
    """Run the live judgement in time order. Returns the route and its (time, message) list."""
    route = Route(sections, record=True)
    sent = []
    for row in sorted([*trains, *infos], key=lambda r: r["time"]):
        at = row["time"]
        if "passages" in row:
            messages = route.trains(at, row["passages"], row["groups"])
        else:
            messages = route.notice(at, row.get("label"))
        sent += [(at, m) for m in messages]
    return route, sent


def report(watches, episodes, days):
    for watch in watches:
        s = watch.section
        judged = len(watch.losses)
        print(f"\n## {s.name}（{s.limit:g}分以上の損失で「{s.action}」）")
        print(
            f"判定 {judged}回 / 不明 {len(watch.unknown)}回 / 損失 {quantiles([x for _, x in watch.losses], '分')}"
        )
        for e in watch.episodes:
            official = any(n.start <= e.end and n.end >= e.start for n in episodes)
            print(
                f"{clock(e.start)}〜{clock(e.end)} {(e.end - e.start) / MINUTE:4.0f}分 "
                f"開始時の損失{e.loss:.0f}分 最大{e.peak:.0f}分 "
                f"{'公式発表あり' if official else '公式発表なし'}"
                f"{'' if e.cleared else ' 終了未確認'}"
            )
        print(f"通知 {len(watch.episodes)}件")
    starts = [e.start for w in watches for e in w.episodes]
    count = Counter((t - timedelta(hours=4)).date().isoformat() for t in starts)
    print("\n## 営業日ごとの通知件数（3区間の合計）")
    for day in days:
        print(day, count[day])


def periods(infos):
    """Consecutive notices other than normal service, including unclassified ones."""
    out = []
    for row in infos:
        label = row.get("label")
        if label in (None, "平常運転"):
            continue
        at = row["time"]
        if out and at - out[-1][1] <= MERGE:
            out[-1][1] = at
            out[-1][2][label] += 1
        else:
            out.append([at, at, Counter({label: 1})])
    return out


def coverage(watch, start, end):
    """Largest loss and the share of polls that could not be judged."""
    near = [(x, t) for t, x in watch.losses if start <= t <= end]
    blind = sum(start <= t <= end for t in watch.unknown)
    if not near:
        return "すべて不明" if blind else "観測なし"
    peak, at = max(near, key=lambda pair: pair[0])
    when = f"({at:%H:%M})" if peak else ""
    return f"最大{peak:.0f}分{when} 不明{blind / (blind + len(near)):.0%}"


def official(watches, infos):
    print("\n## 平常以外の公式発表と区間ごとの損失（発表の30分前〜30分後）")
    for start, end, labels in periods(infos):
        kinds = "、".join(f"{k}×{n}" for k, n in labels.most_common())
        print(f"{clock(start)}〜{clock(end)} {kinds}")
        for w in watches:
            print(f"    {w.section.name} {coverage(w, start - LEAD, end + LEAD)}")


def timeline(watches):
    print("\n## 通知した時間帯の損失の推移（10分ごとの最大、?は不明を半分超含む）")
    for w in watches:
        for e in w.episodes:
            print(f"{w.section.name} {clock(e.start)} に通知")
            at = e.start - 60 * MINUTE
            cells = []
            while at < e.end + 10 * MINUTE:
                until = at + 10 * MINUTE
                values = [x for t, x in w.losses if at <= t < until]
                blind = sum(at <= t < until for t in w.unknown)
                mark = "?" if blind > len(values) else ""
                cells.append(f"{at:%H:%M} {max(values):.0f}{mark}" if values else f"{at:%H:%M} ?")
                at = until
            print("    損失 " + " / ".join(cells))
            near = [x for x in w.ends if e.start - 60 * MINUTE <= x[0] < e.end + 10 * MINUTE]
            cells, last = [], None
            for t, before, after in near:
                if last is None or t - last >= 10 * MINUTE:
                    cells.append(f"{t:%H:%M} {before:.0f}→{after:.0f}")
                    last = t
            print("    遅れ(入口→出口) " + " / ".join(cells))


def sensitivity(trains, sections):
    print("\n## 基準を変えた場合の通知件数")
    for limit in (3, 5, 7, 10, 15):
        watches = simulate(trains, (), [replace(s, limit=limit) for s in sections])[0].watches
        counts = " / ".join(f"{w.section.name} {len(w.episodes)}件" for w in watches)
        print(f"{limit:>2}分以上: {counts}")


def limits(text):
    values = [float(x) for x in text.split(",")]
    if len(values) != len(SECTIONS) or min(values) <= 0:
        raise argparse.ArgumentTypeError(f"need {len(SECTIONS)} positive numbers")
    return values


def main(argv=None, stream=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--limits", type=limits, help="minutes per section, e.g. 20,30,10")
    args = p.parse_args(argv)
    trains, infos = load(stream or sys.stdin)
    if not trains:
        print("駅の通過履歴がありません（通過履歴を保存する版が本番に未反映の可能性があります）")
        return 1
    sections = SECTIONS
    if args.limits:
        sections = [replace(s, limit=limit) for s, limit in zip(SECTIONS, args.limits, strict=True)]
    print(f"{clock(trains[0]['time'])}〜{clock(trains[-1]['time'])} JST / 取得 {len(trains)}回")
    episodes = notices(infos)
    print(f"公式の遅延・見合わせ案内 {len(episodes)}件")
    days = sorted({(r["time"] - timedelta(hours=4)).date().isoformat() for r in trains})
    route, sent = simulate(trains, infos, sections)
    watches = route.watches
    report(watches, episodes, days)
    timeline(watches)
    print(f"\n## 見合わせの発表中で列車を確認できない区間がある（通知 {len(route.stops)}件）")
    for stop in route.stops:
        print(f"{clock(stop.start)}〜{clock(stop.end)} {'、'.join(stop.sections)}")
    print(f"\n## Discord に送る文面（{len(sent)}通）")
    for at, message in sent:
        print(clock(at), message)
    official(watches, infos)
    sensitivity(trains, sections)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
