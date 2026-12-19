"""Direction-specific analysis of synthetic timetable snapshots."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from .comparison import Snapshot
from .matching import Network


@dataclass(frozen=True)
class Bounds:
    low: int
    high: int


@dataclass(frozen=True)
class Counts:
    planned: Bounds
    observed: Bounds

    @property
    def excess(self) -> bool:
        return self.observed.low > self.planned.high


def _instant(network: Network, snapshot: Snapshot, max_skew: timedelta) -> datetime | None:
    if snapshot.reason or not snapshot.rows or snapshot.version != network.schedule.plan.version:
        return None
    times = [row.match.train.generated for row in snapshot.rows]
    if max(times) - min(times) > max_skew:
        return None
    return max(times)


def _order(network: Network, direction: str) -> tuple[str, ...]:
    if direction not in ("in", "out"):
        raise ValueError("unknown direction")
    return network.stations if direction == "out" else network.stations[::-1]


def section(
    network: Network,
    snapshot: Snapshot,
    direction: str,
    start: str,
    end: str,
    *,
    max_skew: timedelta = timedelta(),
) -> Counts | None:
    order = _order(network, direction)
    left, right = order.index(start), order.index(end)
    if left >= right:
        raise ValueError("section must follow direction")
    at = _instant(network, snapshot, max_skew)
    if at is None or snapshot.unseen or any(not r.match.service for r in snapshot.rows):
        return None
    plan = network.schedule.positions(at)

    def count(groups):
        low = high = 0
        for pairs in groups:
            spans = [(order.index(a), order.index(b)) for a, b in pairs]
            low += all(left <= a and b <= right for a, b in spans)
            high += any(a <= right and left <= b for a, b in spans)
        return Bounds(low, high)

    planned, observed = [], []
    for row in snapshot.rows:
        service = row.match.service
        if service.direction != direction:
            continue
        train = row.match.train
        a, b = train.station, train.destination or train.station
        if a not in order or b not in order or order.index(a) > order.index(b):
            return None
        if not (
            order.index(service.stops[0].station) <= order.index(a)
            and order.index(b) <= order.index(service.stops[-1].station)
        ):
            return None
        observed.append(((a, b),))
        if service.identifier in plan:
            planned.append(plan[service.identifier])
    return Counts(count(planned), count(observed))
