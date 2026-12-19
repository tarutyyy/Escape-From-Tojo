from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")


def service_day(at: datetime, cutoff: time) -> date:
    """The local cutoff belongs to the new operating day."""
    if at.utcoffset() is None or cutoff.tzinfo is not None:
        raise ValueError("expected aware timestamp and local cutoff")
    local = at.astimezone(JST)
    return local.date() - timedelta(days=local.time() < cutoff)
