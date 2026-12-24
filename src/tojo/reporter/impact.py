"""東上線の駅付近・駅間・方向別の遅延状況を表示します。"""

import argparse
import json
from datetime import UTC, datetime, timedelta, timezone

from tojo.collector.impact import NAMES, PATH, snapshot
from tojo.collector.schemas import RAILWAY, Train

JST = timezone(timedelta(hours=9))
LABEL = {-1: "上り（池袋方面）", 1: "下り（寄居方面）"}


def demo(now):
    rows = []
    for i, (a, b, d, delay) in enumerate(
        [
            ("Asakadai", None, "Inbound", 360),
            ("Asakadai", None, "Inbound", 0),
            ("Asaka", "Wakoshi", "Inbound", 480),
            ("Wakoshi", "Asaka", "Outbound", 60),
            ("Kawagoe", None, "Outbound", 0),
        ]
    ):
        rows.append(
            Train.model_validate(
                {
                    "owl:sameAs": str(i),
                    "odpt:railway": RAILWAY,
                    "odpt:fromStation": "odpt.Station:Tobu.Tojo." + a,
                    "odpt:toStation": "odpt.Station:Tobu.Tojo." + b if b else None,
                    "odpt:railDirection": "odpt.RailDirection:" + d,
                    "odpt:delay": delay,
                    "dc:date": now.isoformat(),
                    "dct:valid": (now + timedelta(minutes=3)).isoformat(),
                }
            )
        )
    return snapshot(rows, now)


def stamp(value):
    return datetime.fromisoformat(value).astimezone(JST).strftime("%m/%d %H:%M:%S")


def summary(rows):
    if not rows:
        return "観測なし"
    total, late, five = (sum(r[i] for r in rows) for i in (3, 4, 5))
    mins, sec = divmod(max(r[6] for r in rows), 60)
    return f"観測{total}本　遅延{late}本（5分以上{five}本）　最大{mins}分{sec:02}秒"


def scopes(groups, station=None, origin=None, destination=None, direction=None):
    lo, hi = 0, len(NAMES) - 1
    if origin is not None:
        a, b = NAMES.index(origin), NAMES.index(destination)
        if a == b or (direction and (b - a) * direction < 0):
            raise ValueError("出発駅と到着駅の順序・方向を確認してください")
        direction = 1 if a < b else -1
        lo, hi = sorted((a, b))
    for d, label in LABEL.items():
        if direction and d != direction:
            continue
        rows = [r for r in groups if r[0] == d and lo <= r[1] <= hi and lo <= r[2] <= hi]
        if station:
            rows = [r for r in rows if r[1] == r[2] == NAMES.index(station)]
        scope = f"{station}付近" if station else f"{origin}→{destination}" if origin else "全線"
        yield d, label, scope, rows


def render(data, now, station=None, origin=None, destination=None, direction=None):
    if not data or not datetime.fromisoformat(data["at"]) <= now < datetime.fromisoformat(
        data["expires"]
    ):
        raise ValueError("取得失敗または期限切れのため判定できません")
    if not data["groups"]:
        raise ValueError(f"位置と方向が有効な観測なし（除外{data['excluded']}件）")
    first, last = map(stamp, data["generated"])
    lines = [
        f"東上線　取得 {stamp(data['at'])} JST　生成 {first}〜{last}　全線除外{data['excluded']}件"
    ]
    for d, label, scope, rows in scopes(data["groups"], station, origin, destination, direction):
        lines.append(f"{label} {scope}　{summary(rows)}")
        if not station:
            for r in sorted(rows, key=lambda r: (d * r[1], d * r[2])):
                a, b = r[1:3]
                position = NAMES[a] + "付近" if a == b else f"{NAMES[a]}→{NAMES[b]}"
                lines.append(f"  {position}　{summary([r])}")
    lines.append("観測位置での列車の遅れです。記載のない地点は観測なし。到着予測ではありません。")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--station", choices=NAMES, metavar="駅名")
    parser.add_argument("--from", dest="origin", choices=NAMES, metavar="出発駅")
    parser.add_argument("--to", dest="destination", choices=NAMES, metavar="到着駅")
    parser.add_argument("--direction", choices=["上り", "下り"])
    args = parser.parse_args(argv)
    if bool(args.origin) != bool(args.destination) or (args.station and args.origin):
        parser.error("--station または --from と --to の組を指定してください")
    try:
        if args.demo:
            print("【デモ・架空データ】")
            data = demo(datetime.now(UTC))
        else:
            data = json.loads(PATH.read_text())
        print(
            render(
                data,
                datetime.now(UTC),
                args.station,
                args.origin,
                args.destination,
                {"上り": -1, "下り": 1}.get(args.direction),
            )
        )
    except OSError:
        parser.exit(1, "最新の観測がありません。稼働中の収集コンテナで実行してください。\n")
    except (ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"判定不能：{exc}\n")


if __name__ == "__main__":
    main()
