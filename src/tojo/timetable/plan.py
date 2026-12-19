"""Build one operating day's local timetable without fetching or persisting data."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from itertools import pairwise

from .calendar import JST, PlanDay, ScheduleUnavailable, service_day


@dataclass(frozen=True)
class Stop:
    station: str
    arrival: datetime | None
    departure: datetime | None


@dataclass(frozen=True)
class Service:
    identifier: str
    number: str | None
    direction: str
    stops: tuple[Stop, ...]


def normalize(
    plan: PlanDay,
    stations: Sequence[str],
    identifier: str,
    number: str | None,
    direction: str,
    rows: Sequence[Sequence[str | None]],
) -> Service:
    if not identifier or direction not in ("in", "out") or len(rows) < 2:
        raise ScheduleUnavailable("invalid service")
    order = stations if direction == "out" else stations[::-1]
    indices = {station: index for index, station in enumerate(order)}
    if len(indices) != len(order):
        raise ScheduleUnavailable("duplicate station")

    def event(clock: str | None) -> datetime | None:
        if clock is None:
            return None
        try:
            local = time.fromisoformat(clock)
        except (ValueError, TypeError) as exc:
            raise ScheduleUnavailable("invalid clock") from exc
        if local.strftime("%H:%M") != clock:
            raise ScheduleUnavailable("expected HH:MM")
        day = plan.day + timedelta(days=local < plan.cutoff)
        return datetime.combine(day, local, JST)

    stops = []
    previous = -1
    last_time = None
    for i, row in enumerate(rows):
        if len(row) != 3:
            raise ScheduleUnavailable("expected station, arrival and departure")
        station, arrival, departure = row
        if not station or indices.get(station, -1) <= previous:
            raise ScheduleUnavailable("unknown station or invalid order")
        previous = indices[station]
        if (i and arrival is None) or (i < len(rows) - 1 and departure is None):
            raise ScheduleUnavailable("missing event")
        stop = Stop(station, event(arrival), event(departure))
        for stamp in (stop.arrival, stop.departure):
            if stamp is not None:
                if last_time is not None and stamp < last_time:
                    raise ScheduleUnavailable("reversed events")
                last_time = stamp
        stops.append(stop)
    return Service(identifier, number, direction, tuple(stops))


@dataclass(frozen=True)
class Pattern:
    version: str
    calendar: str
    number: str | None
    direction: str
    stops: Sequence[Sequence[str | None]]


@dataclass(frozen=True)
class DaySchedule:
    plan: PlanDay
    services: tuple[Service, ...]

    def positions(self, at: datetime) -> dict[str, tuple[tuple[str, str], ...]]:
        """Return possible station pairs. Equal endpoints denote a station."""
        if service_day(at, self.plan.cutoff) != self.plan.day:
            raise ScheduleUnavailable("timestamp outside selected day")
        minute = at.astimezone(JST).replace(second=0, microsecond=0)
        result = {}
        for service in self.services:
            candidates = []
            for left, right in pairwise(service.stops):
                if left.departure <= minute <= right.arrival:
                    candidates.append((left.station, right.station))
            for stop in service.stops:
                first = stop.arrival or stop.departure
                last = stop.departure or stop.arrival
                if first <= minute <= last:
                    candidates.append((stop.station, stop.station))
            if candidates:
                result[service.identifier] = tuple(candidates)
        return result


def build_schedule(
    plan: PlanDay, stations: Sequence[str], patterns: Mapping[str, Pattern]
) -> DaySchedule:
    services = tuple(
        normalize(plan, stations, key, row.number, row.direction, row.stops)
        for key, row in patterns.items()
        if (row.version, row.calendar) == (plan.version, plan.calendar)
    )
    if not services:
        raise ScheduleUnavailable("no timetable for selected version and calendar")
    return DaySchedule(plan, services)
