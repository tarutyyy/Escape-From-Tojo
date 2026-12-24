"""Latest Tojo observations for an internal, same-container CLI. No train IDs."""

import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from .schemas import Train

STATIONS = {
    "Ikebukuro": "池袋",
    "KitaIkebukuro": "北池袋",
    "ShimoItabashi": "下板橋",
    "Oyama": "大山",
    "NakaItabashi": "中板橋",
    "Tokiwadai": "ときわ台",
    "KamiItabashi": "上板橋",
    "TobuNerima": "東武練馬",
    "ShimoAkatsuka": "下赤塚",
    "Narimasu": "成増",
    "Wakoshi": "和光市",
    "Asaka": "朝霞",
    "Asakadai": "朝霞台",
    "Shiki": "志木",
    "Yanasegawa": "柳瀬川",
    "Mizuhodai": "みずほ台",
    "Tsuruse": "鶴瀬",
    "Fujimino": "ふじみ野",
    "KamiFukuoka": "上福岡",
    "Shingashi": "新河岸",
    "Kawagoe": "川越",
    "Kawagoeshi": "川越市",
    "Kasumigaseki": "霞ヶ関",
    "Tsurugashima": "鶴ヶ島",
    "Wakaba": "若葉",
    "Sakado": "坂戸",
    "KitaSakado": "北坂戸",
    "Takasaka": "高坂",
    "HigashiMatsuyama": "東松山",
    "ShinrinKoen": "森林公園",
    "Tsukinowa": "つきのわ",
    "MusashiRanzan": "武蔵嵐山",
    "Ogawamachi": "小川町",
    "TobuTakezawa": "東武竹沢",
    "MinamiYorii": "みなみ寄居",
    "Obusuma": "男衾",
    "Hachigata": "鉢形",
    "Tamayodo": "玉淀",
    "Yorii": "寄居",
}
# Persisted impact_v1 station indices are fixed. A reordered line needs a new version.
NAMES = tuple(STATIONS.values())
INDEX = {"odpt.Station:Tobu.Tojo." + code: i for i, code in enumerate(STATIONS)}
DIRECTIONS = {"odpt.RailDirection:Inbound": -1, "odpt.RailDirection:Outbound": 1}
PATH = Path("/dev/shm") / f"tojo-impact-{os.getuid()}.json"
MAX_AGE = timedelta(seconds=60)


class PassageCounter:
    """Keep identifiers in memory only. Seed on startup to avoid recounting trains."""

    def __init__(self):
        self.seen = {}
        self.ready = False

    def begin(self, at):
        self.seen = {k: t for k, t in self.seen.items() if at - t < timedelta(hours=4)}

    def record(self, train, direction, station, at):
        key = train.identifier, direction, station
        new = key not in self.seen
        self.seen[key] = at
        return self.ready and new


def snapshot(rows: list[Train], at: datetime, excluded=0, counter=None):
    passages = Counter()
    if counter is not None:
        counter.begin(at)
    groups = defaultdict(list)
    generated = []
    newest = {}
    expires = at + MAX_AGE
    for train in rows:
        direction = DIRECTIONS.get(train.direction)
        start = INDEX.get(train.station)
        end = INDEX.get(train.destination or train.station)
        if (
            direction is None
            or start is None
            or end is None
            or (end - start) * direction < 0
            or not train.generated <= at < train.valid
        ):
            excluded += 1
            continue
        if counter is not None and counter.record(train, direction, start, at):
            passages[direction, start, train.delay] += 1
        key = direction, start, end
        groups[key].append(train.delay)
        newest[key] = max(newest.get(key, train.generated), train.generated)
        generated.append(train.generated)
        expires = min(expires, train.valid)
    if counter is not None and generated:
        counter.ready = True
    result = {
        "at": at.isoformat(),
        "expires": expires.isoformat(),
        "generated": [min(generated).isoformat(), max(generated).isoformat()] if generated else [],
        "excluded": excluded,
        "groups": [
            [
                d,
                a,
                b,
                len(ds),
                sum(v > 0 for v in ds),
                sum(v >= 300 for v in ds),
                max(ds),
                int(newest[d, a, b].timestamp()),
            ]
            for (d, a, b), ds in sorted(groups.items())
        ],
    }
    if counter is not None:
        result["passages"] = [[*key, count] for key, count in sorted(passages.items())]
    return result


def publish_snapshot(data):
    """Replace even on failure so a lost feed doesn't look like normal service."""
    tmp = None
    try:
        with NamedTemporaryFile(dir=PATH.parent, delete=False, mode="w") as f:
            tmp = Path(f.name)
            json.dump(data, f)
        tmp.replace(PATH)
    except OSError:
        print("impact snapshot unavailable", flush=True)
        for path in (tmp, PATH):
            if path:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
