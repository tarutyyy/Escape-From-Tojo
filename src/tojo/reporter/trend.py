"""指定地点・乗車区間の遅延を、連続する二つの時間帯で比較します。"""

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

import psycopg

from .impact import JST, NAMES, demo, scopes

MINUTE = timedelta(minutes=1)


def history(end, window):
    with psycopg.connect(connect_timeout=5) as db:
        db.execute("SET TRANSACTION READ ONLY")
        return db.execute(
            """SELECT finished_at, impact_v1 FROM dashboard.local_impact
            WHERE finished_at > %s AND finished_at <= %s ORDER BY finished_at""",
            (end - 2 * window * MINUTE, end),
        ).fetchall()


@dataclass(frozen=True)
class Point:
    maximum: int
    five: int
    total: int


def series(records, end, window, **filters):
    """One sample per minute per direction; a cached generation counts only once."""
    start = end - 2 * window * MINUTE
    result = {
        label + " " + scope: [None] * (2 * window) for _, label, scope, _ in scopes([], **filters)
    }
    latest = {}
    for at, data in records:
        if not start < at <= end:
            continue
        index = 2 * window - 1 - (end - at) // MINUTE
        for _, label, scope, rows in scopes(data["groups"], **filters):
            if not rows:
                continue
            key = label + " " + scope
            generation = max(r[7] for r in rows)
            if generation <= latest.get(key, -1):
                continue
            latest[key] = generation
            result[key][index] = Point(
                max(r[6] for r in rows), sum(r[5] for r in rows), sum(r[3] for r in rows)
            )
    return result


def metrics(points):
    values = [p for p in points if p is not None]
    if not values:
        return None
    return median(p.maximum for p in values), median(p.five / p.total for p in values)


def classify(points):
    mid = len(points) // 2
    halves = points[:mid], points[mid:]
    if any(sum(p is not None for p in part) * 3 < mid for part in halves):
        return "判定保留（観測不足）"
    if not any(points[-3:]):
        return "判定保留（直近の観測なし）"
    if any(not any(points[i : i + 5]) for i in range(len(points) - 4)):
        return "判定保留（5分以上の空白）"
    before, after = map(metrics, halves)
    deltas = (after[0] - before[0], round((after[1] - before[1]) * 100, 8))
    signs = {
        1 if delta > 0 else -1
        for delta, limit in zip(deltas, (120, 20), strict=True)
        if abs(delta) >= limit
    }
    if len(signs) > 1:
        return "判定保留（指標が逆方向）"
    if not signs:
        return "横ばい"
    return "拡大傾向" if 1 in signs else "回復傾向"


def describe(points):
    result = metrics(points)
    if not result:
        return "観測なし"
    count = sum(p is not None for p in points)
    return f"最大遅延の中央値 {result[0] / 60:.1f}分、5分以上の割合の中央値 {result[1]:.1%}（{count}/{len(points)}分）"


def report(records, end, window, detail=False, **filters):
    lines = [f"東上線 {end.astimezone(JST):%Y-%m-%d %H:%M:%S} JST時点　各{window}分を比較"]
    if not records:
        return lines + ["判定保留（対象期間に履歴なし）"]
    partial = sum(data["excluded"] > 0 for _, data in records)
    lines.append(f"全線の取得{len(records)}回、うち除外を含む取得{partial}回")
    stale = end - records[-1][0] > MINUTE
    for key, points in series(records, end, window, **filters).items():
        verdict = "判定保留（取得途絶）" if stale else classify(points)
        lines.extend(
            [
                f"{key}　{verdict}",
                "  前半 " + describe(points[:window]),
                "  後半 " + describe(points[window:]),
            ]
        )
        if detail:
            lines.append("  観測枠の終了時刻　最大遅延　5分以上/観測本数")
            for i, p in enumerate(points):
                t = end - (len(points) - 1 - i) * MINUTE
                value = f"{p.maximum}秒　{p.five}/{p.total}本" if p else "観測なし"
                lines.append(f"  {t.astimezone(JST):%H:%M:%S}　{value}")
    return lines


def example(end, window):
    for i in reversed(range(2 * window)):
        at = end - i * MINUTE
        data = demo(at)
        if i >= window:
            for row in data["groups"]:
                if row[0] == -1:
                    row[4:7] = [1, 0, 60]
        yield at, data


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--station", choices=NAMES, metavar="駅名")
    p.add_argument("--from", dest="origin", choices=NAMES, metavar="出発駅")
    p.add_argument("--to", dest="destination", choices=NAMES, metavar="到着駅")
    p.add_argument("--direction", choices=["上り", "下り"])
    p.add_argument("--window", type=int, default=15, help="比較する各期間の長さ（5〜120分）")
    p.add_argument("--at", type=datetime.fromisoformat, help="判定日時（ISO形式、既定は日本時間）")
    p.add_argument("--detail", action="store_true", help="1分ごとの履歴を表示")
    p.add_argument("--demo", action="store_true")
    args = p.parse_args(argv)
    if not 5 <= args.window <= 120:
        p.error("--window は5〜120分です")
    if bool(args.origin) != bool(args.destination) or (args.station and args.origin):
        p.error("--station または --from と --to の組を指定してください")
    filters = {
        "station": args.station,
        "origin": args.origin,
        "destination": args.destination,
        "direction": {"上り": -1, "下り": 1}.get(args.direction),
    }
    end = args.at or datetime.now(JST)
    if end.tzinfo is None:
        end = end.replace(tzinfo=JST)
    try:
        list(scopes([], **filters))
        if args.demo:
            print("【デモ・架空データ】")
            records = list(example(end, args.window))
        else:
            records = history(end, args.window)
        print("\n".join(report(records, end, args.window, args.detail, **filters)))
    except psycopg.Error:
        p.exit(
            1, "履歴を取得できません。DB接続・読み取り権限・マイグレーションを確認してください。\n"
        )
    except ValueError as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
