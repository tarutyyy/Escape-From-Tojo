"""Direction-specific analysis of synthetic timetable snapshots."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .calendar import service_day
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
    plan = network.schedule.plan
    if any(service_day(t, plan.cutoff) != plan.day for t in times):
        return None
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


@dataclass(frozen=True)
class Frame:
    snapshot: Snapshot
    # Positive evidence, keyed by service ID. Missing toStation alone is insufficient.
    stopped: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Departure:
    service: str
    scheduled: datetime
    earliest: datetime
    latest: datetime


def calls(network: Network, station: str, direction: str) -> dict[str, datetime]:
    order = _order(network, direction)
    if station not in order:
        raise ValueError("unknown station")
    departures = {
        service.identifier: stop.departure
        for service in network.schedule.services
        if service.direction == direction
        for stop in service.stops
        if stop.station == station and stop.departure is not None
    }
    return dict(sorted(departures.items(), key=lambda pair: pair[1]))


def _states(
    network: Network, frame: Frame, station: str, direction: str, scheduled: dict[str, datetime]
):
    order = _order(network, direction)
    target = order.index(station)
    states = {}
    for row in frame.snapshot.rows:
        service = row.match.service
        if service is None:
            return None
        key = service.identifier
        if key not in scheduled:
            continue
        train = row.match.train
        a, b = train.station, train.destination or train.station
        if a not in order or b not in order or order.index(a) > order.index(b):
            return None
        if order.index(a) < order.index(service.stops[0].station) or order.index(b) > order.index(
            service.stops[-1].station
        ):
            return None
        if order.index(a) < target and order.index(b) <= target:
            states[key] = "approaching"
        elif key in frame.stopped and a == station and b == station:
            states[key] = "stopped"
        elif order.index(a) >= target and order.index(b) > target:
            states[key] = "past"
    return states


def departure_windows(
    network: Network,
    station: str,
    direction: str,
    previous: Frame,
    current: Frame,
    *,
    max_gap: timedelta,
) -> list[Departure]:
    scheduled = calls(network, station, direction)
    times = []
    states = []
    for frame in (previous, current):
        stamp = _instant(network, frame.snapshot, timedelta())
        state = _states(network, frame, station, direction, scheduled)
        if stamp is None or state is None or frame.snapshot.unseen:
            return []
        times.append(stamp)
        states.append(state)
    if not timedelta() < current.snapshot.received - previous.snapshot.received <= max_gap:
        return []
    if not timedelta() < times[1] - times[0] <= max_gap:
        return []
    return [
        Departure(key, scheduled[key], *times)
        for key in scheduled
        if states[0].get(key) == "stopped" and states[1].get(key) == "past"
    ]


@dataclass(frozen=True)
class Headway:
    first: str
    second: str
    planned: timedelta
    minimum: timedelta
    maximum: timedelta
    pending: bool

    @property
    def extended(self) -> bool:
        # Minute precision permits almost one extra minute between scheduled events.
        return not self.pending and self.minimum >= self.planned + timedelta(minutes=1)


def headways(
    network: Network, station: str, direction: str, frames: Iterable[Frame], *, max_gap: timedelta
) -> list[Headway]:
    """Return complete intervals and at most one ongoing elapsed-time range."""
    if max_gap <= timedelta():
        raise ValueError("max_gap must be positive")
    scheduled = calls(network, station, direction)
    keys = list(scheduled)
    results = []
    previous = None
    last = None
    pending = None
    for frame in frames:
        pending = None
        stamp = _instant(network, frame.snapshot, timedelta())
        states = _states(network, frame, station, direction, scheduled)
        if stamp is None or frame.snapshot.unseen or states is None:
            previous = last = None
            continue
        if previous is not None:
            old = _instant(network, previous.snapshot, timedelta())
            if (
                not timedelta() < stamp - old <= max_gap
                or not timedelta() < frame.snapshot.received - previous.snapshot.received <= max_gap
            ):
                previous = last = None
        if previous is not None:
            events = departure_windows(
                network, station, direction, previous, frame, max_gap=max_gap
            )
            if len(events) > 1:
                last = None
            elif events:
                event = events[0]
                if last and keys.index(event.service) == keys.index(last.service) + 1:
                    results.append(
                        Headway(
                            last.service,
                            event.service,
                            event.scheduled - last.scheduled,
                            event.earliest - last.latest,
                            event.latest - last.earliest,
                            False,
                        )
                    )
                last = event
        if last and keys.index(last.service) + 1 < len(keys):
            following = keys[keys.index(last.service) + 1]
            if states.get(following) in ("stopped", "approaching"):
                pending = Headway(
                    last.service,
                    following,
                    scheduled[following] - last.scheduled,
                    stamp - last.latest,
                    stamp - last.earliest,
                    True,
                )
            # After scheduled arrival, a missing late train no longer appears in unseen.
            elif states.get(following) == "past" or stamp >= scheduled[following]:
                last = None
        previous = frame
    if pending:
        results.append(pending)
    return results
