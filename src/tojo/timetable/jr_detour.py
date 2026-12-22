"""池袋へのJR迂回を、選択した通常ダイヤの発時刻から見積もる。"""

import argparse
import re
from dataclasses import dataclass
from html.parser import HTMLParser

import httpx

from tojo.detour import minutes

BASE = "https://timetables.jreast.co.jp"
LINES = {"埼京線": ("0525", "628u"), "武蔵野線": ("0550", "708d")}


class Paper(HTMLParser):
    """Preserve empty station cells: columns correspond to trains."""

    def __init__(self):
        super().__init__()
        self.rows = {}
        self.inside = False
        self.cell = None
        self.row = []

    def handle_starttag(self, tag, attrs):
        if tag == "table" and dict(attrs).get("class") == "paper_table":
            self.inside = True
        if not self.inside:
            return
        if tag == "tr":
            self.row = []
        if tag in ("td", "th"):
            if dict(attrs).get("colspan", "1") != "1":
                raise ValueError("時刻表の列構成が変わりました")
            self.cell = ""

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if not self.inside:
            return
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(self.cell.strip())
            self.cell = None
        if tag == "tr" and len(self.row) >= 3:
            self.rows[tuple(self.row[:2])] = self.row[2:]
        if tag == "table":
            self.inside = False


def minute(value):
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("時刻は HH:MM で指定してください")
    hour, mins = map(int, value.split(":"))
    return (hour + (24 if hour < 3 else 0)) * 60 + mins


def clock(value):
    return ("翌" if value >= 1440 else "") + f"{value // 60 % 24:02}:{value % 60:02}"


@dataclass(frozen=True)
class Ride:
    number: str
    origin: str
    destination: str
    depart: int
    end: int


def rides(html, day, origin, destination):
    table = Paper()
    table.feed(html)
    keys = [("列車番号", ""), ("運転日", ""), (origin, "発"), (destination, "発")]
    if not all(table.rows.get(k) for k in keys):
        raise ValueError(f"{origin}→{destination}の時刻表を読み取れません")
    result = []
    for number, kind, start, end in zip(*(table.rows[k] for k in keys), strict=True):
        if kind not in ("全日", day) or not all(re.fullmatch(r"\d{4}", v) for v in (start, end)):
            continue
        a, b = (minute(v[:2] + ":" + v[2:]) for v in (start, end))
        if number and a < b:
            result.append(Ride(number, origin, destination, a, b))
    if not result:
        raise ValueError("通常ダイヤの直通列車を読み取れません")
    return result


def fetch(client, line, day):
    station, code = LINES[line]
    index = client.get(f"{BASE}/timetable/list{station}.html").raise_for_status()
    suffix = "1" if day == "平日" else "2"
    match = re.search(rf'href="\.\./(\d{{4}}/timetable-v/{code}{suffix}\.html)"', index.text)
    if not match:
        raise ValueError(f"{line}の時刻表へのリンクが見つかりません")
    url = f"{BASE}/{match[1]}"
    return url, client.get(url).raise_for_status().text


def journey(legs, start, walk, transfer):
    # Earliest arrival at each fixed interchange dominates all later arrivals.
    path = []
    ready = start + walk
    for options in legs:
        ride = min(
            (r for r in options if r.depart >= ready), key=lambda r: (r.end, r.depart), default=None
        )
        if ride is None:
            return []
        path.append(ride)
        ready = ride.end + transfer
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m tojo.detour timetable", description=__doc__)
    parser.add_argument("--from", dest="origin", choices=["川越", "朝霞台"], required=True)
    parser.add_argument("--day", choices=["平日", "土休日"], required=True)
    parser.add_argument("--depart", type=minute, required=True, metavar="HH:MM")
    parser.add_argument("--walk", type=minutes, required=True, help="最初のJRホームまでの分")
    parser.add_argument("--transfer", type=minutes, help="武蔵浦和の乗換分")
    parser.add_argument("--tojo", type=minutes, help="運転再開後に池袋までかかる分")
    parser.add_argument("--resume", type=minutes, help="再開までの分")
    args = parser.parse_args(argv)
    via = args.origin == "朝霞台"
    if via != (args.transfer is not None):
        parser.error("--transfer は朝霞台のときだけ必須です")
    if args.tojo == 0:
        parser.error("--tojo は1分以上です")
    if args.resume is not None and args.tojo is None:
        parser.error("--resume には --tojo が必要です")
    route = [("埼京線", "武蔵浦和" if via else "川越", "池袋")]
    if via:
        route.insert(0, ("武蔵野線", "北朝霞", "武蔵浦和"))
    legs = []
    versions = set()
    try:
        with httpx.Client(timeout=12) as client:
            for line, origin, dest in route:
                url, html = fetch(client, line, args.day)
                versions.add(url.removeprefix(BASE).split("/")[1])
                print(f"{line} {args.day} {url}")
                legs.append(rides(html, args.day, origin, dest))
    except (ValueError, httpx.HTTPError) as exc:
        parser.error(f"時刻表取得・解析エラー {exc}")
    if len(versions) != 1:
        parser.error("路線間で時刻表の版が異なります")
    path = journey(legs, args.depart, args.walk, args.transfer or 0)
    if not path:
        parser.exit(1, "指定した営業日内に条件を満たす接続がありません。\n")
    print(f"{args.origin} {clock(args.depart)} 出発（通常ダイヤ、着時刻は発時刻で代用）")
    at = args.depart
    for i, r in enumerate(path):
        walk = args.transfer if i else args.walk
        print(
            f"{'乗換' if i else '徒歩'}{walk}分、待ち{r.depart - at - walk}分 → "
            f"{r.number} {r.origin} {clock(r.depart)}発 → {r.destination} {clock(r.end)}頃"
        )
        at = r.end
    total = at - args.depart
    print(f"池袋まで約{total}分")
    if args.tojo is not None:
        limit = total - args.tojo
        print(
            "今すぐ再開しても迂回が早い" if limit < 0 else f"再開まで{limit}分を超えると迂回が早い"
        )
        if args.resume is not None:
            diff = args.resume - limit
            print(
                f"迂回が約{diff}分早い"
                if diff > 0
                else f"東上線を待つ（約{args.resume + args.tojo}分）"
            )


if __name__ == "__main__":
    main()
