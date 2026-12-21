"""JST service window and staggered polling for the systemd job."""

import json
import os
from datetime import UTC, datetime, time, timedelta, timezone
from time import monotonic, sleep

import httpx
import psycopg
from psycopg.types.json import Jsonb

from . import repository
from .client import fetch
from .config import LiveSettings
from .demo import simulation
from .detector import Detector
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


def trial_day(spec, now):
    """Keep the pre-trial labels on the configured operating day only.

    A setting left in place must not change other days. An unreadable setting keeps them.
    """
    if not spec:
        return False
    from tojo.timetable.calendar import service_day

    try:
        config = json.loads(spec)
        return config["day"] == service_day(now, time.fromisoformat(config["cutoff"])).isoformat()
    except (ValueError, KeyError, TypeError):
        return True


def report(detection):
    """Log counts only; train identifiers are never printed."""
    active, started, cleared, delay, latency = detection
    if started or cleared:
        print(
            f"detect delayed={active} new={started} cleared={cleared} "
            f"max_delay_s={delay} latency_s={latency}",
            flush=True,
        )


def collect(db, client, key, live, *, shadow=None, acquired=False):
    spec = os.environ.get("TOJO_SHADOW_TRIAL") if live else None
    if not acquired:
        repository.acquire(db)
    blocked = getattr(shadow, "blocked", None)
    anchor = datetime.now(UTC)
    start = monotonic()
    extra = None
    previous = {}
    detector = Detector()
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
                print("skipped", endpoint, scheduled.isoformat(), flush=True)
                continue
            if blocked is not None and blocked.is_set():
                return 78
            attempt = repository.reserve(db, endpoint, scheduled)
            if attempt is None:
                previous.pop(endpoint, None)
                detector.gap()
                continue
            if not active(datetime.now(UTC), extra) or (blocked is not None and blocked.is_set()):
                db.execute(
                    "UPDATE monitor.attempt SET outcome='interrupted' WHERE id=%s", (attempt,)
                )
                return 78 if blocked is not None and blocked.is_set() else 0
            result = fetch(client, endpoint, key)
            sample = observe(endpoint, result.payload, result.finished)
            summary = None
            if not live and result.outcome in ("ok", "empty"):
                summary = sample.summary(previous.get(endpoint))
            service = (
                (
                    *service_record(endpoint, sample, baseline=trial_day(spec, result.finished)),
                    Jsonb(sample.exclusions),
                )
                if result.outcome in ("ok", "empty")
                else None
            )
            detection = None
            if endpoint == TRAIN:
                if result.outcome in ("ok", "empty"):
                    events = detector.update(sample.rows, result.finished)
                    detection = detector.summary(events)
                else:
                    detector.gap()
            repository.finish(db, attempt, result, summary, service, detection)
            if not live:
                previous[endpoint] = sample.fingerprint()
            if endpoint == TRAIN and sample.rows:
                extra = extension(sample, result.finished)
            if shadow is not None and endpoint == TRAIN:
                try:
                    shadow.submit(result.finished, sample.rows)
                except Exception:  # noqa: BLE001 - isolate comparison failures without logging payloads
                    shadow = None
                    print("shadow disabled", flush=True)
            print(endpoint, result.outcome, result.status, flush=True)
            if detection:
                report(detection)
            if result.status in (401, 403, 429) or 0 in result.remaining or result.retry_after > 0:
                if blocked is not None:
                    blocked.set()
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
            spec = os.environ.get("TOJO_SHADOW_TRIAL") if live else None
            if not spec:
                return collect(db, client, key, live)
            repository.acquire(db)
            try:
                from . import trial

                session = trial.start(spec, key, END)
            except Exception:  # noqa: BLE001 - optional setup must not interrupt collection
                return collect(db, client, key, live, acquired=True)
            try:
                return collect(db, client, key, live, shadow=session[0], acquired=True)
            finally:
                trial.stop(session)
    except psycopg.Error:
        print("database unavailable or write failed")
        return 1
