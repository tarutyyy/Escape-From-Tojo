"""Replay stored counts under many detection rules and score them against announcements.

Input is JSON lines on stdin, produced by ``scripts/export-replay.sql``:
  {"api":"Train","time":ISO,"generated":ISO|null,"bins":[7 ints]|null}
  {"api":"TrainInformation","time":ISO,"label":str|null}

Only counts are stored, so this is a line-level approximation of the live detector: a poll
is "over the threshold" when any train is, and a different train may continue a streak.
Announcements are the reference, but they are late and human-written, so "no announcement"
does not prove "no delay". Treat the false-detection rate as an upper bound.
"""

import argparse
import itertools
import json
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta

from tojo.collector.detector import BINS

POSITIVE = ("遅延の案内", "運転見合わせの案内")
FEW = 5  # fewer announcement episodes than this make the table anecdotal


@dataclass(frozen=True)
class Poll:
    time: datetime
    generated: datetime | None
    bins: tuple[int, ...] | None  # None: not stored, so the poll cannot be judged


@dataclass(frozen=True)
class Span:
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Result:
    enter: int
    leave: int
    confirm: int
    matched: int
    missed: int
    false: int
    flaps: int
    leads: tuple[float, ...]  # seconds; positive means detection came before the notice


def load(stream):
    polls, notices = [], []
    for line in stream:
        if not line.strip():
            continue
        row = json.loads(line)
        time = datetime.fromisoformat(row["time"])
        if row["api"] == "Train":
            generated = row.get("generated")
            bins = row.get("bins")
            if bins is not None and len(bins) != len(BINS):
                raise ValueError("bins length does not match detector.BINS")
            polls.append(
                Poll(
                    time,
                    datetime.fromisoformat(generated) if generated else None,
                    tuple(bins) if bins is not None else None,
                )
            )
        else:
            label = row.get("label") or ""
            positive = any(word in label for word in POSITIVE)
            notices.append((time, positive if label else None))
    polls.sort(key=lambda p: p.time)
    notices.sort(key=lambda n: n[0])
    return polls, notices


def window(polls, notices, since, until):
    def keep(t):
        return (since is None or t >= since) and (until is None or t < until)

    return [p for p in polls if keep(p.time)], [n for n in notices if keep(n[0])]


def observed(polls, max_gap):
    """Hours covered by polls; gaps longer than max_gap count only up to max_gap."""
    total = timedelta()
    for a, b in itertools.pairwise(polls):
        total += min(b.time - a.time, max_gap)
    return total.total_seconds() / 3600


def detect(polls, enter, leave, confirm, max_gap):
    """Return detection spans. A span with no clear ends at the last poll."""
    column = {limit: i for i, limit in enumerate(BINS)}
    spans = []
    streak = 0
    last = prev = start = None
    for poll in polls:
        if prev is not None and poll.time - prev > max_gap:
            streak, last = 0, None  # pending streaks are no longer consecutive
        prev = poll.time
        if poll.bins is None:
            streak, last = 0, None
            continue
        if poll.generated is not None:
            if last is not None and poll.generated <= last:
                continue  # same data again: neither confirms nor clears
            last = poll.generated
        if start is not None:
            if poll.bins[column[leave]] == 0:
                spans.append(Span(start, poll.time))
                start, streak = None, 0
            continue
        if poll.bins[column[enter]] > 0:
            streak += 1
            if streak >= confirm:
                start = poll.time
        else:
            streak = 0
    if start is not None and prev is not None:
        spans.append(Span(start, prev))
    return spans


def announcements(notices, merge_gap):
    """Merge positive notices closer than merge_gap into one episode."""
    spans = []
    for time, positive in notices:
        if not positive:
            continue
        if spans and time - spans[-1].end <= merge_gap:
            spans[-1] = Span(spans[-1].start, time)
        else:
            spans.append(Span(time, time))
    return spans


def score(spans, episodes, lead, rule):
    enter, leave, confirm = rule
    matched = flaps = 0
    leads = []
    claimed = set()
    for episode in episodes:
        low = episode.start - lead
        hits = [i for i, s in enumerate(spans) if low <= s.start <= episode.end]
        claimed.update(hits)
        if hits:
            matched += 1
            flaps += len(hits) - 1
            leads.append((episode.start - spans[hits[0]].start).total_seconds())
    return Result(
        enter,
        leave,
        confirm,
        matched,
        len(episodes) - matched,
        len(spans) - len(claimed),
        flaps,
        tuple(leads),
    )


def rules(enters, confirms):
    """Each enter threshold with no hysteresis and with one step of hysteresis."""
    for enter in enters:
        lower = [b for b in BINS if b < enter]
        for leave in dict.fromkeys([enter, *lower[-1:]]):
            for confirm in confirms:
                yield enter, leave, confirm


def generation_steps(polls):
    """Seconds between distinct consecutive generation times."""
    stamps = [p.generated for p in polls if p.generated is not None]
    return [(b - a).total_seconds() for a, b in itertools.pairwise(stamps) if b > a]


def evaluate(polls, notices, *, enters, confirms, lead, merge_gap, max_gap):
    episodes = announcements(notices, merge_gap)
    hours = observed(polls, max_gap)
    results = [
        score(detect(polls, *rule, max_gap), episodes, lead, rule)
        for rule in rules(enters, confirms)
    ]
    return episodes, hours, results


def render(polls, episodes, hours, results, current):
    steps = generation_steps(polls)
    out = [
        f"取得 {len(polls)}回 / 観測 {hours:.1f}時間 / 公式の遅延案内 {len(episodes)}件",
    ]
    if steps:
        q = statistics.quantiles(steps, n=20) if len(steps) > 1 else steps
        out.append(
            f"生成時刻の更新間隔 中央値 {statistics.median(steps):.0f}秒 / "
            f"p95 {q[-1]:.0f}秒 / 更新 {len(steps)}回"
        )
    if len(episodes) < FEW:
        out.append(f"注意: 公式の遅延案内が{FEW}件未満です。順位づけには使えません。")
    out.append("")
    out.append("enter leave confirm | 検知 見逃し 誤検知/日 反転 | 先行時間(秒) 中央値 最小〜最大")
    for r in results:
        rate = f"{r.false / (hours / 24):.1f}" if hours else "-"
        if r.leads:
            lead = f"{statistics.median(r.leads):+.0f} {min(r.leads):+.0f}〜{max(r.leads):+.0f}"
        else:
            lead = "-"
        mark = "  <- 現行" if (r.enter, r.leave, r.confirm) == current else ""
        out.append(
            f"{r.enter:>5} {r.leave:>5} {r.confirm:>7} | {r.matched:>4} {r.missed:>6} "
            f"{rate:>8} {r.flaps:>4} | {lead}{mark}"
        )
    return "\n".join(out)


def ints(text):
    values = [int(x) for x in text.split(",")]
    if any(v not in BINS for v in values):
        raise argparse.ArgumentTypeError(f"values must be among {BINS}")
    return values


def main(argv=None, stream=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--since", type=datetime.fromisoformat, help="ISO time with offset")
    p.add_argument("--until", type=datetime.fromisoformat, help="ISO time with offset")
    p.add_argument("--enter", type=ints, default=[180, 300, 420, 600])
    p.add_argument("--confirm", type=ints_any, default=[1, 2, 3])
    p.add_argument("--lead-minutes", type=float, default=30, help="how early counts as a match")
    p.add_argument("--merge-minutes", type=float, default=10, help="join notices closer than this")
    p.add_argument("--max-gap", type=float, default=40, help="seconds; longer gaps break streaks")
    args = p.parse_args(argv)
    polls, notices = window(*load(stream or sys.stdin), args.since, args.until)
    if not polls:
        print("Train の取得がありません")
        return 1
    episodes, hours, results = evaluate(
        polls,
        notices,
        enters=args.enter,
        confirms=args.confirm,
        lead=timedelta(minutes=args.lead_minutes),
        merge_gap=timedelta(minutes=args.merge_minutes),
        max_gap=timedelta(seconds=args.max_gap),
    )
    print(render(polls, episodes, hours, results, current=(300, 180, 2)))
    return 0


def ints_any(text):
    values = [int(x) for x in text.split(",")]
    if any(v < 1 for v in values):
        raise argparse.ArgumentTypeError("confirm must be at least 1")
    return values


if __name__ == "__main__":
    raise SystemExit(main())
