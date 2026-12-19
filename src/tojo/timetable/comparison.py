"""Compare a single snapshot. Recompute at display time to enforce expiry."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from tojo.collector.schemas import Train

from .calendar import ScheduleUnavailable
from .matching import Match, Network, match

Positions = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Comparison:
    match: Match
    planned: Positions
    offset: tuple[int, int] | None
    reason: str


@dataclass(frozen=True)
class Snapshot:
    at: datetime
    received: datetime
    version: str
    rows: tuple[Comparison, ...]
    unseen: tuple[str, ...]
    reason: str


def compare_position(network: Network, item: Match, positions: dict[str, Positions]) -> Comparison:
    service = item.service
    if service is None:
        return Comparison(item, (), None, item.reason)
    planned = positions.get(service.identifier, ())
    if not planned:
        return Comparison(item, (), None, "終着予定後")
    order = network.stations if service.direction == "out" else network.stations[::-1]
    row = item.train
    if row.station not in order or (row.destination and row.destination not in order):
        return Comparison(item, planned, None, "駅不明")
    start = order.index(row.station)
    end = order.index(row.destination or row.station)
    if not (
        order.index(service.stops[0].station)
        <= start
        <= end
        <= order.index(service.stops[-1].station)
    ):
        return Comparison(item, planned, None, "区間不整合")
    indices = [order.index(station) for pair in planned for station in pair]
    # Positive values mean ahead, in units of interstation intervals.
    return Comparison(item, planned, (start - max(indices), end - min(indices)), item.reason)


def compare(network: Network, rows: Sequence[Train], received: datetime, at: datetime) -> Snapshot:
    if received.utcoffset() is None or at.utcoffset() is None or at < received:
        raise ValueError("expected aware times in reception order")
    version = network.schedule.plan.version
    live = [r for r in rows if r.generated <= received and at < r.valid]
    if not live:
        return Snapshot(
            at, received, version, (), (), "欠測" if not rows else "期限切れまたは時刻不整合"
        )
    plans = {}
    for row in live:
        if row.generated not in plans:
            try:
                plans[row.generated] = network.schedule.positions(row.generated)
            except ScheduleUnavailable:
                return Snapshot(at, received, version, (), (), "営業日と計画の不一致")
    matches = [
        m
        for m in match(network, [r for r in rows if r.generated <= received < r.valid])
        if at < m.train.valid
    ]
    results = tuple(compare_position(network, m, plans[m.train.generated]) for m in matches)
    # Compare the planned set at the freshest generation, never at reception time.
    claimed = {s.identifier for m in matches for s in m.candidates}
    unseen = tuple(sorted(set(plans[max(plans)]) - claimed))
    return Snapshot(at, received, version, results, unseen, "")
