"""Compare first positive observations in a manually selected incident window."""

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from tojo.site import JST

PERIOD = {"Site": 60, "TrainInformation": 30, "Train": 15}


def state(r, threshold):
    if r["outcome"] != "ok" or not r.get("usable", True):
        return None
    if r.get("valid") and datetime.fromisoformat(r["valid"]) <= r["time"]:
        return None
    if r["api"] == "Train":
        return r["delay"] >= threshold
    label = r.get("label") or ""
    if "遅延の案内" in label or "運転見合わせの案内" in label:
        return True
    if label in ("平常運転", "予告"):
        return False
    return None


def first(rows, start, end, threshold, thin=False):
    prev = None
    last_bucket = None
    n = 0
    unknown = 0
    for r in rows:
        t = r["time"]
        if t >= end:
            break
        bucket = int(t.timestamp()) // 60
        if thin and bucket == last_bucket:
            continue
        last_bucket = bucket
        current = state(r, threshold)
        if t >= start:
            n += 1
            unknown += current is None
            if current:
                period = 60 if thin else PERIOD[r["api"]]
                lower = None
                if (
                    prev
                    and (t - prev["time"]).total_seconds() <= 1.5 * period
                    and (not prev.get("valid") or datetime.fromisoformat(prev["valid"]) > t)
                ):
                    lower = prev["time"]
                return (lower, t), n, unknown
        prev = r if current is False else None
    return None, n, unknown


def difference(a, b):
    if not a or not b or not a[0] or not b[0]:
        return "比較不能"
    delta = (b[1] - a[1]).total_seconds()
    order = "順序不明"
    if a[1] <= b[0]:
        order = "左が先"
    elif b[1] <= a[0]:
        order = "右が先"
    return f"右−左 {delta:+.1f}秒 ({order})"


def report(groups, start, end, threshold, thin):
    print("毎分最初の受信" if thin else "全受信", f"Train 最大遅延≧{threshold}秒")
    found = {}
    for api, rows in groups.items():
        event, n, unknown = first(rows, start, end, threshold, thin)
        found[api] = event
        if event:
            lo, hi = event
            print(
                api,
                lo.strftime("%H:%M:%S") if lo else "開始不明",
                "→",
                hi.strftime("%H:%M:%S.%f")[:-3],
            )
        else:
            print(api, "候補なし" if n > unknown else "有効判定なし", f"受信{n} 判定不能{unknown}")
    for a, b in (("Train", "Site"), ("Train", "TrainInformation"), ("TrainInformation", "Site")):
        print(a, b, difference(found[a], found[b]))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("start")
    p.add_argument("end")
    p.add_argument("--site", type=Path)
    p.add_argument("--threshold", type=int, default=180)
    args = p.parse_args()
    start, end = [datetime.fromisoformat(x).replace(tzinfo=JST) for x in (args.start, args.end)]
    if end <= start or args.threshold <= 0:
        p.error("invalid window or threshold")
    meta = json.loads(next(sys.stdin))
    day = datetime.fromisoformat(meta["day"]).replace(hour=4, minute=30, tzinfo=JST)
    if not day <= start < end <= day + timedelta(hours=22, minutes=30):
        p.error("対象は1営業日内 04:30〜翌03:00")
    groups = {k: [] for k in PERIOD}

    def read(stream):
        for line in stream:
            row = json.loads(line)
            row["time"] = datetime.fromisoformat(row["time"]).astimezone(JST)
            if row["time"] < datetime.fromisoformat(meta["asof"]):
                groups[row["api"]].append(row)

    read(sys.stdin)
    if args.site:
        from sqlite3 import connect

        with connect(args.site.resolve().as_uri() + "?mode=ro", uri=True) as db:
            read(
                x[0]
                for x in db.execute(
                    "select payload from site where payload is not null and tick>? order by tick",
                    (datetime.fromisoformat(meta["asof"]).timestamp() - 604800,),
                )
            )
    print("JST", start, end, "集計時点", meta["asof"])
    print("同一事象か要確認。予告の誤分類を含み得る。時刻差は初回受信の差。")
    for thin in (False, True):
        report(groups, start, end, args.threshold, thin)


if __name__ == "__main__":
    main()
