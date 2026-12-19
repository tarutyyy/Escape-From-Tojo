"""Build one operating day's local timetable without fetching or persisting data."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from .calendar import JST, PlanDay, ScheduleUnavailable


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
    for i, (station, arrival, departure) in enumerate(rows):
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
