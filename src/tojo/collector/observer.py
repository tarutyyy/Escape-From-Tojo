from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import ValidationError

from .schemas import RAILWAY, TRAIN, Information, TimedRow, Train


@dataclass
class Observation:
    total: int
    expired: int
    rows: list[Train | Information]

    exclusions: Counter[str] = field(default_factory=Counter)

    def fingerprint(self):
        if not self.rows or len(self.rows) != self.total:
            return None
        return tuple(sorted(row.content() for row in self.rows))

    def summary(self, previous):
        times = [r.generated for r in self.rows]
        current = self.fingerprint()
        changed = current != previous if current is not None and previous is not None else None
        return (
            self.total,
            self.expired,
            len(times),
            min(times, default=None),
            max(times, default=None),
            changed,
        )


def observe(endpoint, payload, now: datetime):
    model = Train if endpoint == TRAIN else Information
    reasons = Counter()
    rows = []
    seen = set()
    duplicates = set()
    for item in payload:
        try:
            if TimedRow.model_validate(item).valid <= now:
                reasons["expired"] += 1
                continue
            row = model.model_validate(item)
        except ValidationError as exc:
            error = exc.errors(include_input=False, include_url=False)[0]
            loc = error["loc"]
            name = loc[0] if loc and isinstance(loc[0], str) else "record"
            kind = error["type"]
            if name == "odpt:delay" and kind == "greater_than_equal":
                reasons["negative_delay"] += 1
            else:
                reasons[f"{name}/{kind}"] += 1
            continue
        if row.railway != RAILWAY:
            reasons["other_railway"] += 1
            continue
        if row.generated >= row.valid:
            reasons["invalid_interval"] += 1
            continue
        if isinstance(row, Train):
            if row.identifier in seen:
                duplicates.add(row.identifier)
            seen.add(row.identifier)
        rows.append(row)
    if duplicates:
        reasons["duplicate"] = sum(r.identifier in duplicates for r in rows)
        rows = [r for r in rows if r.identifier not in duplicates]
    return Observation(len(payload), reasons["expired"], rows, reasons)


def compare_trains(old: dict[str, Train], new: dict[str, Train]):
    """Count position and delay changes, then their same-generation subsets."""
    common = old.keys() & new.keys()
    moved = [
        k
        for k in common
        if (old[k].station, old[k].destination) != (new[k].station, new[k].destination)
    ]
    delays = [k for k in common if old[k].delay != new[k].delay]
    return (
        len(moved),
        len(delays),
        sum(old[k].generated == new[k].generated for k in moved),
        sum(old[k].generated == new[k].generated for k in delays),
    )
