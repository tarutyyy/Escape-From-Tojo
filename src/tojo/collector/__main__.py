import argparse
import json
from datetime import UTC, datetime
from time import sleep

import httpx
import psycopg
from pydantic import ValidationError

from . import notify, repository
from .client import fetch
from .config import LiveSettings
from .demo import simulation
from .observer import observe
from .scheduler import pause, slots
from .schemas import INFO, TRAIN
from .status import describe


def poll(client, endpoint, key, db=None, scheduled=None, previous=None):
    if db is not None:
        attempt = repository.reserve(db, endpoint, scheduled)
        if attempt is None:
            previous.pop(endpoint, None)
            return None
    result = fetch(client, endpoint, key)
    sample = observe(endpoint, result.payload, result.finished)
    if db is not None:
        summary = (
            sample.summary(previous.get(endpoint)) if result.outcome in ("ok", "empty") else None
        )
        repository.finish(db, attempt, result, summary)
        previous[endpoint] = sample.fingerprint()
    print(
        json.dumps(
            {
                "source": "demo" if db is not None else "ODPT",
                "received": result.finished.isoformat(),
                "endpoint": endpoint,
                "outcome": result.outcome,
                "http": result.status,
                "elapsed_ms": result.elapsed_ms,
                "remaining": result.remaining,
                "status": describe(endpoint, sample, datetime.now(UTC)),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return result


def live():
    try:
        key = LiveSettings().odpt_challenge_api_key.get_secret_value().strip()
    except ValidationError:
        key = ""
    if not key:
        raise SystemExit("ODPT_CHALLENGE_API_KEY required")
    failed = False
    with httpx.Client(timeout=5, trust_env=False) as client:
        for endpoint in (TRAIN, INFO):
            if datetime.now(UTC) >= datetime.fromisoformat("2027-03-12T00:00:00+09:00"):
                raise SystemExit("challenge collection disabled")
            result = poll(client, endpoint, key)
            if pause(result, 1):
                raise SystemExit("request failed; stopping single run")
            failed |= result.outcome not in ("ok", "empty")
    return int(failed)


def demo(interval, cycles):
    with httpx.Client(transport=simulation()) as client:
        while True:
            try:
                with repository.connect() as db:
                    repository.acquire(db)
                    previous = {}
                    failures = 0
                    for endpoint, scheduled in slots(interval, cycles, previous):
                        result = poll(client, endpoint, "demo", db, scheduled, previous)
                        if result is None:
                            continue
                        delay = pause(result, failures + 1)
                        if delay:
                            previous.clear()
                            failures += 1
                            sleep(delay)
                        else:
                            failures = 0
                    return 0
            except psycopg.Error:
                print("database unavailable or write failed", flush=True)
                if cycles:
                    return 1
                sleep(5)


def notify_test():
    notifier = notify.from_env(live=False)
    if notifier is None:
        raise SystemExit(f"{notify.ENV} required")
    sent = notifier.sender.post("【テスト】ESCAPE FROM TOJO の通知テストです")
    notifier.close()
    print("sent" if sent else "not sent")
    return 0 if sent else 1


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="mode")
    modes.add_parser("live-once")
    modes.add_parser("scheduled").add_argument("--live", action="store_true")
    modes.add_parser("notify-test")
    demo_parser = modes.add_parser("demo")
    demo_parser.add_argument("--cycles", type=int, default=1, help="0 for continuous simulation")
    demo_parser.add_argument("--interval", type=int, default=2, help="seconds per API")
    args = parser.parse_args()
    if args.mode == "scheduled":
        from .operating import run

        return run(args.live)
    if args.mode == "live-once":
        return live()
    if args.mode == "notify-test":
        return notify_test()
    if args.mode == "demo":
        if args.interval < 1 or args.cycles < 0:
            parser.error("interval >= 1 and cycles >= 0 required")
        return demo(args.interval, args.cycles)
    print("offline: choose demo or live-once")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
