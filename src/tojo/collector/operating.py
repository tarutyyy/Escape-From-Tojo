"""JST service window and staggered polling for the systemd job."""

from datetime import UTC, datetime, time, timedelta, timezone
from time import monotonic, sleep

import httpx
import psycopg
from psycopg.types.json import Jsonb

from . import impact, notify, repository
from .client import fetch
from .config import LiveSettings
from .demo import simulation
from .detector import Detector, bins
from .observer import observe
from .schemas import INFO, TRAIN
from .status import service_record

JST = timezone(timedelta(hours=9))
END = datetime(2027, 3, 12, tzinfo=JST)
PLAN = ((0, TRAIN), (7.5, INFO), (15, TRAIN))


def active(now, extend_until=None):
    local = now.astimezone(JST)
    if local >= END:
        return False
    clock = local.time()
    if clock >= time(4, 30) or clock < time(2):
        return True
    return clock < time(3) and extend_until is not None and now < extend_until


def extension(sample, now):
    # At least one train delayed by ten minutes. Never outlive its validity.
    return max(
        (min(r.valid, now + timedelta(minutes=2)) for r in sample.rows if r.delay >= 600),
        default=None,
    )


def report(detection):
    """Log counts only; train identifiers are never printed."""
    active, started, cleared, delay, latency, _ = detection
    if started or cleared:
        print(
            f"detect delayed={active} new={started} cleared={cleared} "
            f"max_delay_s={delay} latency_s={latency}",
            flush=True,
        )


def collect(db, client, key, live, notifier=None):
    repository.acquire(db)
    anchor = datetime.now(UTC)
    start = monotonic()
    extra = None
    previous = {}
    detector = Detector()
    counter = impact.PassageCounter()
    cycle = failures = 0
    while True:
        for offset, endpoint in PLAN:
            tick = cycle * 30 + offset
            wait = start + tick - monotonic()
            if wait > 0:
                sleep(wait)
            now = datetime.now(UTC)
            if not active(now, extra):
                return 0
            scheduled = anchor + timedelta(seconds=tick)
            if monotonic() - start - tick > 2:
                previous.pop(endpoint, None)
                detector.gap()
                if notifier:
                    notifier.gap()
                print("skipped", endpoint, scheduled.isoformat(), flush=True)
                continue
            attempt = repository.reserve(db, endpoint, scheduled)
            if attempt is None:
                previous.pop(endpoint, None)
                detector.gap()
                if notifier:
                    notifier.gap()
                continue
            if not active(datetime.now(UTC), extra):
                db.execute(
                    "UPDATE monitor.attempt SET outcome='interrupted' WHERE id=%s", (attempt,)
                )
                return 0
            result = fetch(client, endpoint, key)
            sample = observe(endpoint, result.payload, result.finished)
            summary = None
            if not live and result.outcome in ("ok", "empty"):
                summary = sample.summary(previous.get(endpoint))
            service = (
                (*service_record(endpoint, sample), Jsonb(sample.exclusions))
                if result.outcome in ("ok", "empty")
                else None
            )
            detection = None
            if endpoint == TRAIN:
                if result.outcome in ("ok", "empty"):
                    events = detector.update(sample.rows, result.finished)
                    detection = (*detector.summary(events), bins(sample.rows))
                else:
                    detector.gap()
                    if notifier:
                        notifier.gap()
            seen = None
            if detection is not None:
                seen = impact.snapshot(
                    sample.rows, result.finished, sample.total - len(sample.rows), counter
                )
            local = seen if live else None
            repository.finish(db, attempt, result, summary, service, detection, local=local)
            if live and endpoint == TRAIN:
                impact.publish_snapshot(local or {})
            if not live:
                previous[endpoint] = sample.fingerprint()
            if endpoint == TRAIN and sample.rows:
                extra = extension(sample, result.finished)
            print(endpoint, result.outcome, result.status, flush=True)
            if detection:
                report(detection)
                if notifier and sample.rows:
                    notifier.update(detection[0], detection[3], result.finished)
                elif notifier:
                    notifier.gap()  # no usable train is unknown, not recovered
            if notifier and seen:
                notifier.trains(result.finished, seen)
            if notifier and endpoint == INFO and service:
                notifier.notice(result.finished, service[6])  # announcement category
            if result.status in (401, 403, 429) or 0 in result.remaining or result.retry_after > 0:
                print("collection blocked; review before restarting", flush=True)
                return 78
            if result.outcome in ("network_error", "timeout", "http_error"):
                failures += 1
                previous.clear()
                sleep(min(300, 15 * 2 ** min(5, failures - 1)))
            else:
                failures = 0
        cycle += 1


def run(live=False):
    if not active(datetime.now(UTC)):
        print("outside monitoring hours")
        return 0
    if live:
        from pydantic import ValidationError

        try:
            key = LiveSettings().odpt_challenge_api_key.get_secret_value().strip()
        except ValidationError:
            key = ""
        if not key:
            print("missing ODPT key")
            return 78
    else:
        key = "demo"
    try:
        with (
            repository.connect(live=live) as db,
            httpx.Client(
                transport=None if live else simulation(), timeout=5, trust_env=False
            ) as client,
        ):
            notifier = notify.from_env(live)
            try:
                return collect(db, client, key, live, notifier)
            finally:
                if notifier:
                    notifier.close()
    except psycopg.Error:
        print("database unavailable or write failed")
        return 1
