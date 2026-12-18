"""Read one operating day's aggregate observations as JSON lines."""

import itertools
import json
import sys
from collections import Counter
from datetime import datetime
from math import ceil

THRESHOLD = 600


def quality(rows, period):
    print("通信", dict(Counter(r["outcome"] for r in rows)))
    samples = [r for r in rows if r["usable"] is not None]
    valid = [r for r in samples if r["usable"]]
    excluded = sum(r["excluded"] for r in samples)
    total = excluded + sum(r["usable"] for r in samples)
    reasons = Counter()
    for r in samples:
        reasons.update(r["reasons"] or {"未計測": r["excluded"]})
    rate = f"{excluded / total:.2%}" if total else "算出不可"
    print(
        f"集計あり {len(samples)}回、有効対象あり {len(valid)}回、除外 {excluded}/{total}件 ({rate})",
        {k: v for k, v in reasons.items() if v},
    )
    ages = sorted(r["age"] for r in valid)
    if ages:
        print(
            f"最新生成から受信まで p95 {ages[ceil(0.95 * len(ages)) - 1]:.1f}秒、最大 {max(ages):.1f}秒"
        )
    gaps = [(b["time"] - a["time"]).total_seconds() for a, b in itertools.pairwise(valid)]
    if gaps:
        print(
            f"有効観測間隔 最大 {max(gaps):.1f}秒、{period * 1.5:g}秒超 {sum(g > period * 1.5 for g in gaps)}回"
        )


def segments(rows, period, asof):
    """Split on unavailable data, long gaps, expiry and state transitions."""
    group = []
    start = "初回"
    key = None
    for r in rows:
        state = None
        if r["usable"]:
            state = r["signature"] if r["api"] == "TrainInformation" else r["delay"] >= THRESHOLD
        if group:
            prev = group[-1]
            gap = (r["time"] - prev["time"]).total_seconds() > 1.5 * period or prev["valid"] <= r[
                "time"
            ]
            if gap or state is None or state != key:
                end = "変化"
                if state is None or (r["time"] - prev["time"]).total_seconds() > 1.5 * period:
                    end = "観測断"
                elif gap:
                    end = "一部または全件の期限到来"
                yield start, group, end, r["time"] if end == "変化" else None
                group = []
                start = end
        if state is not None:
            key = state
            group.append(r)
        else:
            start = "観測断"
    if group:
        last = group[-1]
        fresh = last["valid"] > asof and (asof - last["time"]).total_seconds() <= (
            40 if period == 15 else 75
        )
        yield start, group, "最新" if fresh else "以後不明", None


def report(stream):
    meta = json.loads(next(stream))
    asof = datetime.fromisoformat(meta["asof"])
    print(meta["day"], "営業日 / 集計時点", asof.isoformat(timespec="seconds"))
    data = []
    for line in stream:
        r = json.loads(line)
        for k in ("time", "valid"):
            if r[k]:
                r[k] = datetime.fromisoformat(r[k])
        data.append(r)
    for api, period in (("Train", 15), ("TrainInformation", 30)):
        print("\n", api)
        rows = [r for r in data if r["api"] == api]
        if not rows:
            print("観測なし")
            continue
        quality(rows, period)
        if period == 15:
            high = [r for r in rows if r["delay"] is not None and r["delay"] >= THRESHOLD]
            if high:
                top = max(high, key=lambda r: r["delay"])
                print(
                    f"600秒以上 {len(high)}回 初回 {high[0]['time']:%T} 最終 {high[-1]['time']:%T} 最大 {top['delay']}秒 ({top['time']:%T})"
                )
            else:
                print("600秒以上の観測なし")
        print("最大遅延600秒以上の区間" if period == 15 else "公式文面別の区間")
        for start, g, end, at in segments(rows, period, asof):
            if period == 15:
                peak = max(g, key=lambda r: r["delay"])
                if peak["delay"] < THRESHOLD:
                    continue
                label = f"最大{peak['delay']}秒 ({peak['time']:%H:%M:%S} 遅延{peak['count']}/{peak['usable']}本)"
                if at:
                    end = "600秒未満を観測"
            else:
                label = g[0]["label"]
            print(
                f"{g[0]['time']:%H:%M:%S}〜{g[-1]['time']:%H:%M:%S}",
                start,
                label,
                len(g),
                "回",
                end,
                at.strftime("%H:%M:%S") if at else "",
            )


if __name__ == "__main__":
    report(sys.stdin)
