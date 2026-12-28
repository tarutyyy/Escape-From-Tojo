"""Replay stored inbound passages and show when みずほ台 → 池袋 would need another choice.

Input is JSON lines on stdin, produced by ``scripts/export-route.sql``. Nothing is sent.

Each section has its own action, so each is judged by the time lost *inside* it. Trains that
arrive late but then run normally do not make the section worth avoiding. When a train
that entered is overdue at the exit, the overdue time counts too, because a stopped train's
reported delay may lag. The loss approximates a passenger's; it is not a measured arrival time.
"""

import argparse
import json
import statistics
import sys
from bisect import bisect_right
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from tojo.reporter.accuracy import JST, LEAD, MERGE, clock, notices, quantiles

MINUTE = timedelta(minutes=1)
RECENT = 10 * MINUTE  # passages at each end whose median delays are compared
KEEP = 40 * MINUTE
# Trains leaving now entered about one transit time ago. Delays there may have changed quickly
# and real transit times vary, so the highest median over these shifts is the reference.
SHIFTS = (-5, 0, 5, 10)
FEWEST = 2
GRACE = 5.0  # minutes a train may be overdue at the exit without counting as lost
ENTER = 3 * MINUTE
LEAVE = 5 * MINUTE
DARK = 10 * MINUTE  # a section without a judged loss for this long cannot be seen
SUSPENDED = "運転見合わせの案内"
BREAK = 5 * MINUTE  # longer without data: start over


@dataclass(frozen=True)
class Section:
    name: str
    entry: tuple[int, ...]  # station numbers at or just past the entrance
    exit: tuple[int, ...]
    transit: float  # usual minutes from entry to exit, approximate
    limit: float  # minutes lost before the action is worthwhile
    action: str


# 池袋 0, 和光市 10, 朝霞台 12, みずほ台 15. Express trains may skip a number, so use neighbours.
SECTIONS = (
    Section("みずほ台→朝霞台", (15, 14), (12, 11), 8, 20, "出発を見合わせる"),
    Section("朝霞台→和光市", (12, 11), (10, 9), 5, 30, "朝霞台で武蔵野線へ"),
    Section("和光市→池袋", (10, 9), (2, 1, 0), 15, 10, "和光市で有楽町線・副都心線へ"),
)


@dataclass
class Episode:
    start: datetime
    loss: float
    peak: float
    end: datetime
    cleared: bool = False


@dataclass
class Watch:
    """Track one section. Each return above the limit after clearing is a new episode."""

    section: Section
    passed: dict[str, deque] = field(default_factory=lambda: {"entry": deque(), "exit": deque()})
    waiting: datetime | None = None  # when the oldest train still expected at the exit entered
    since: datetime | None = None  # start of the current run toward a state change
    episode: Episode | None = None
    episodes: list[Episode] = field(default_factory=list)
    losses: list[tuple[datetime, float]] = field(default_factory=list)
    unknown: list[datetime] = field(default_factory=list)
    ends: list[tuple] = field(default_factory=list)  # (time, entry, exit) delays in minutes

    def reset(self):
        self.passed = {"entry": deque(), "exit": deque()}
        self.waiting = None
        self.since = None
        self.episode = None

    def loss(self, at, groups):
        """Minutes lost in the section, or None when it cannot be judged."""
        s = self.section
        inside = sum(g[3] for g in groups if s.exit[0] < g[1] <= s.entry[0])
        if groups and not inside:
            self.waiting = None  # other trains are visible, so this section really is empty
        if not inside or not self.passed["exit"]:
            return None
        overdue = 0.0
        if self.waiting:
            overdue = (at - self.waiting) / MINUTE - s.transit - GRACE
        after = self.delay("exit", at)
        before = [self.delay("entry", at - (s.transit + x) * MINUTE) for x in SHIFTS]
        before = max((x for x in before if x is not None), default=None)
        added = 0.0
        if after is not None and before is not None:
            added = after - before
            self.ends.append((at, before, after))
        elif not self.waiting:
            return None  # nothing measured is not the same as nothing lost
        return max(0.0, overdue, added)

    def delay(self, key, until):
        """Median delay in minutes of passages in the RECENT window ending at ``until``."""
        values = [delay for t, delay in self.passed[key] if until - RECENT < t <= until]
        return statistics.median(values) / 60 if len(values) >= FEWEST else None

    def update(self, at, passages, groups):
        for key, stations in (("entry", self.section.entry), ("exit", self.section.exit)):
            queue = self.passed[key]
            for _, station, delay, count in passages:
                if station in stations:
                    queue.extend([(at, delay)] * count)
            while len(queue) > 1 and at - queue[0][0] > KEEP:
                queue.popleft()
        entered = [t for t, _ in self.passed["entry"]]
        if self.passed["exit"] and self.passed["exit"][-1][0] == at:
            # Trains are not followed individually: assume those due by now have left.
            due = at - self.section.transit * MINUTE
            self.waiting = next((t for t in entered if t > due), None)
        elif self.waiting is None and entered and entered[-1] == at:
            self.waiting = at
        loss = self.loss(at, groups)
        if loss is None:
            self.unknown.append(at)
            self.since = None  # unknown neither starts nor ends an episode
            return
        self.losses.append((at, loss))
        current = self.episode
        if current:
            current.end = at
            current.peak = max(current.peak, loss)
        turning = loss < self.section.limit / 2 if current else loss >= self.section.limit
        if not turning:
            self.since = None
            return
        self.since = self.since or at
        if at - self.since < (LEAVE if current else ENTER):
            return
        self.since = None
        if current:
            current.cleared = True
            self.episode = None
        else:
            self.episode = Episode(at, loss, loss, at)
            self.episodes.append(self.episode)


def load(stream):
    trains, infos = [], []
    for line in stream:
        if line.strip():
            row = json.loads(line)
            row["time"] = datetime.fromisoformat(row["time"]).astimezone(JST)
            (trains if row["api"] == "Train" else infos).append(row)
    return sorted(trains, key=lambda r: r["time"]), sorted(infos, key=lambda r: r["time"])


def replay(trains, sections=SECTIONS):
    watches = [Watch(s) for s in sections]
    prev = None
    for row in trains:
        for watch in watches:
            if prev and row["time"] - prev > BREAK:
                watch.reset()
            watch.update(row["time"], row["passages"], row["groups"])
        prev = row["time"]
    return watches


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


def blocked(watches, infos):
    """Announced suspensions during which some section could not be judged."""
    seen = [[t for t, _ in w.losses] for w in watches]
    out = []
    since = current = prev = begin = None
    for row in infos:
        at = row["time"]
        if prev and at - prev > BREAK:
            since = current = begin = None
        prev = at
        begin = begin or at
        dark = [
            w.section.name
            for w, times in zip(watches, seen, strict=True)
            if at - max([begin, *times[: bisect_right(times, at)][-1:]]) >= DARK
        ]
        # Trains may reappear for a while; the same suspension must not be announced twice.
        state = SUSPENDED in (row.get("label") or "") and bool(dark or current)
        if current:
            current[1] = at
        if state == bool(current):
            since = None
            continue
        since = since or at
        if at - since < (LEAVE if current else ENTER):
            continue
        since = None
        if current:
            current = None
        else:
            current = [at, at, dark]
            out.append(current)
    return out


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
        watches = replay(trains, [replace(s, limit=limit) for s in sections])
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
    watches = replay(trains, sections)
    report(watches, episodes, days)
    timeline(watches)
    stops = blocked(watches, infos)
    print(f"\n## 見合わせの発表中で列車を確認できない区間がある（通知 {len(stops)}件）")
    for start, end, dark in stops:
        print(f"{clock(start)}〜{clock(end)} {'、'.join(dark)}")
    official(watches, infos)
    sensitivity(trains, sections)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
