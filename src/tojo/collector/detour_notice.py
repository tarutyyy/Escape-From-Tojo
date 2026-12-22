"""Scheduled JR alternatives for the live collector's operating period."""

from datetime import date, datetime, time

import httpx

from tojo.timetable import jr_detour as jr
from tojo.timetable.calendar import JST, service_day

WALK = 5
TRANSFER = 6
# Cabinet Office holidays and JR East's winter schedule through the collector cutoff.
HOLIDAYS = {date(2027, 1, 11), date(2027, 2, 11), date(2027, 2, 23)}


def calendar(day: date) -> str:
    if not date(2026, 12, 1) <= day < date(2027, 3, 12):
        raise ValueError("outside verified calendar")
    winter = date(2026, 12, 30) <= day <= date(2027, 1, 3)
    return "土休日" if winter or day.weekday() >= 5 or day in HOLIDAYS else "平日"


def alternatives(at: datetime) -> str:
    # Round up to give the reader at least the stated walk time.
    local = at.astimezone(JST)
    day = service_day(local, time(3))
    kind = calendar(day)
    start = jr.minute(local.strftime("%H:%M")) + 1
    if start >= 27 * 60:
        return "JR迂回候補：営業日が終了しました。"
    with httpx.Client(timeout=2, trust_env=False) as client:
        saikyo_url, saikyo = jr.fetch(client, "埼京線", kind)
        musashino = None
        try:
            url, html = jr.fetch(client, "武蔵野線", kind)
            if url.rsplit("/", 1)[0] == saikyo_url.rsplit("/", 1)[0]:
                musashino = html
        except (ValueError, httpx.HTTPError):
            print("detour unavailable: Musashino", flush=True)

    lines = [f"**池袋へのJR迂回候補**（{jr.clock(start)}出発想定・{kind}）"]
    for origin in ("川越", "朝霞台"):
        via = origin == "朝霞台"
        try:
            legs = [jr.rides(saikyo, kind, "武蔵浦和" if via else "川越", "池袋")]
            if via:
                if musashino is None:
                    raise ValueError("missing connecting timetable")
                legs.insert(0, jr.rides(musashino, kind, "北朝霞", "武蔵浦和"))
        except ValueError:
            lines.append(f"・{origin}：時刻表を確認できません")
            continue
        path = jr.journey(legs, start, WALK, TRANSFER)
        if not path:
            lines.append(f"・{origin}：本営業日の対象経路に接続なし")
            continue
        prefix = "朝霞台 → 北朝霞（武蔵野線）" if via else "川越（川越線・埼京線）"
        route = f"{prefix}{jr.clock(path[0].depart)}発"
        if via:
            route += f" → 武蔵浦和（埼京線）{jr.clock(path[1].depart)}発"
        end = path[-1].end
        lines.append(f"・{route} → 池袋 {jr.clock(end)}頃（約{end - start}分）")
    lines.append(
        f"徒歩{WALK}分、武蔵浦和の乗換{TRANSFER}分を想定。通常の発時刻から推定。臨時変更・遅延・運休は未反映です。"
    )
    return "\n".join(lines)
