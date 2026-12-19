from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")


def service_day(at: datetime, cutoff: time) -> date:
    """The local cutoff belongs to the new operating day."""
    if at.utcoffset() is None or cutoff.tzinfo is not None:
        raise ValueError("expected aware timestamp and local cutoff")
    local = at.astimezone(JST)
    return local.date() - timedelta(days=local.time() < cutoff)


class ScheduleUnavailable(ValueError):
    """Do not interpret an unknown plan as an empty service."""


@dataclass(frozen=True)
class PlanDay:
    day: date
    version: str
    calendar: str
    cutoff: time


def select_day(
    at: datetime,
    cutoff: time,
    versions: Mapping[str, tuple[date, date]],
    exceptions: Mapping[date, str | None],
) -> PlanDay:
    day = service_day(at, cutoff)
    matches = [key for key, (first, last) in versions.items() if first <= day <= last]
    if len(matches) != 1 or not matches[0]:
        raise ScheduleUnavailable(f"missing or overlapping versions for {day}")
    calendar = exceptions.get(day, "weekend" if day.weekday() >= 5 else "weekday")
    if not calendar:
        raise ScheduleUnavailable(f"unknown calendar for {day}")
    return PlanDay(day, matches[0], calendar, cutoff)
