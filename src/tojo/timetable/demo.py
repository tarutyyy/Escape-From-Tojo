"""Offline demonstration with the synthetic Phase 1 timetable."""

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

from tojo.collector.observer import observe
from tojo.collector.schemas import RAILWAY, TRAIN

from .calendar import JST, select_day
from .comparison import Snapshot, compare
from .matching import Network
from .plan import Pattern, build_schedule


def replay(data: dict):
    versions = {
        k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in data["versions"].items()
    }
    patterns = {k: Pattern(*v) for k, v in data["services"].items()}
    for name, _, stamp, observation, *_ in data["cases"]:
        generated = datetime.fromisoformat(stamp).replace(tzinfo=JST)
        received = generated + timedelta(seconds=data["received_after_seconds"].get(name, 0))
        plan = select_day(generated, time(3), versions, {})
        network = Network(
            build_schedule(plan, data["stations"], patterns),
            RAILWAY,
            data["operator"],
            tuple(data["stations"]),
            data["termini"],
        )
        rows = []
        if observation:
            number, direction, start, end, delay, reference, terminus = observation
            record = {
                "owl:sameAs": name,
                "odpt:railway": RAILWAY,
                "odpt:operator": data["operator"],
                "dc:date": generated.isoformat(),
                "dct:valid": (generated + timedelta(seconds=data["valid_seconds"])).isoformat(),
                "odpt:trainNumber": number,
                "odpt:railDirection": direction,
                "odpt:fromStation": start,
                "odpt:toStation": end,
                "odpt:delay": delay,
                "odpt:trainTimetable": reference,
                "odpt:destinationStation": terminus,
            }
            sample = observe(TRAIN, [record], received)
            rows = sample.rows
            if sample.expired:
                yield name, Snapshot(received, received, plan.version, (), (), "期限切れ")
                continue
        yield name, compare(network, rows, received, received)


def render(snapshot: Snapshot) -> str:
    lines = [f"判定 {snapshot.at.isoformat()}  版 {snapshot.version}"]
    if snapshot.reason:
        return lines[0] + "  判定不能・" + snapshot.reason
    for result in snapshot.rows:
        item = result.match
        row = item.train
        age = (snapshot.received - row.generated).total_seconds()
        planned = " / ".join(a if a == b else f"{a}→{b}" for a, b in result.planned) or "—"
        actual = row.station + (f"→{row.destination}" if row.destination else "")
        offset = f"{result.offset[0]:+d}〜{result.offset[1]:+d}駅間" if result.offset else "—"
        service = item.service.identifier if item.service else "—"
        status = {"unique": "一意", "ambiguous": "曖昧", "unmatched": "候補なし"}[item.status]
        lines.append(
            f"{row.identifier}  {status} {service}（{item.reason}）  予定 {planned}  観測 {actual}  差 {offset}  遅延 {row.delay}秒"
        )
        lines.append(
            f"生成 {row.generated.isoformat()}  受信時の古さ {age:g}秒  期限 {row.valid.isoformat()}"
        )
        if result.reason != item.reason:
            lines.append("位置判定不能・" + result.reason)
    lines.append("計画側のみ（運休未確定） " + (", ".join(snapshot.unseen) or "なし"))
    return "\n".join(lines)


def main():
    data = json.loads(Path("tests/fixtures/timetable/cases.json").read_text())
    print("架空ダイヤ・独立した観測例（位置差は進行方向が正）")
    for name, snapshot in replay(data):
        print(f"\n[{name}] {render(snapshot)}")


if __name__ == "__main__":
    main()
