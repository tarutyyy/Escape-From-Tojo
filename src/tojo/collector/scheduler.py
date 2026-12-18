from datetime import UTC, datetime, timedelta
from time import monotonic, sleep

from .schemas import INFO, TRAIN


def slots(interval, cycles, previous):
    """Alternate APIs half a period apart. Never replay missed ticks."""
    anchor = datetime.now(UTC)
    start = monotonic()
    tick = 0
    while not cycles or tick < cycles * 2:
        offset = tick * interval / 2
        scheduled = anchor + timedelta(seconds=offset)
        endpoint = (TRAIN, INFO)[tick % 2]
        tick += 1
        wait = start + offset - monotonic()
        if (tick > 1 and wait <= 0) or (wait > 0 and late(wait, start + offset, interval / 2)):
            previous.pop(endpoint, None)
            print(scheduled.isoformat(), endpoint, "skipped: missed slot", flush=True)
            continue
        yield endpoint, scheduled


def late(wait, deadline, tolerance):
    sleep(wait)
    return monotonic() >= deadline + tolerance


def pause(result, failures):
    if result.status in (401, 403):
        raise SystemExit("authentication failed")
    if 0 in result.remaining:
        raise SystemExit("quota exhausted")
    if result.status == 429:
        return max(60, result.retry_after)
    if result.outcome in ("timeout", "network_error", "http_error"):
        return max(result.retry_after, min(300, 2 ** min(failures, 9)))
    return 0
