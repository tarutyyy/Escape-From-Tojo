"""Run inside the collector container against tojo_test only."""

from datetime import UTC, datetime, timedelta

import httpx
import psycopg

from tojo.collector import repository
from tojo.collector.__main__ import poll
from tojo.collector.client import Result
from tojo.collector.demo import simulation
from tojo.collector.schemas import TRAIN
from tojo.reporter.impact import demo

now = datetime.now(UTC)
with repository.connect() as db:
    assert db.info.dbname == "tojo_test"
    repository.acquire(db)
    with repository.connect() as other:
        try:
            repository.acquire(other)
        except SystemExit as exc:
            assert "already running" in str(exc)
        else:
            raise AssertionError("second collector acquired lock")
    attempt = repository.reserve(db, TRAIN, now)
    assert attempt and repository.reserve(db, TRAIN, now) is None
    try:
        repository.finish(db, attempt, Result("ok", now, 0, 200), (-1, 0, 0, None, None, None))
    except psycopg.errors.CheckViolation:
        pass
    else:
        raise AssertionError("invalid summary committed")
    query = "SELECT outcome FROM monitor.attempt WHERE id=%s"
    assert db.execute(query, (attempt,)).fetchone() == ("pending",)

with repository.connect() as db:
    repository.acquire(db)
    assert db.execute(query, (attempt,)).fetchone() == ("interrupted",)
    previous = {}
    with httpx.Client(transport=simulation()) as client:
        poll(client, TRAIN, "demo", db, now + timedelta(seconds=1), previous)
        assert previous[TRAIN]
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        poll(client, TRAIN, "demo", db, now + timedelta(seconds=2), previous)
        assert previous[TRAIN] is None
print("collector DB checks passed")

with repository.connect() as db:
    repository.acquire(db)
    attempt = repository.reserve(db, TRAIN, now + timedelta(seconds=3))
    data = demo(now)
    data["passages"] = [[-1, 12, 360, 1]]
    repository.finish(
        db,
        attempt,
        Result("ok", now, 0, 200),
        None,
        None,
        (2, 1, 0, 420, 15.0, [3, 3, 2, 2, 1, 0, 0]),
        local=data,
    )
    stored = db.execute(
        "SELECT impact_v1 FROM observation.detection WHERE attempt_id=%s", (attempt,)
    ).fetchone()[0]
    assert stored == {"groups": data["groups"], "excluded": 0, "passages": data["passages"]}
    row = db.execute(
        "SELECT active,started,max_delay_s,latency_s,delay_bins FROM observation.detection WHERE attempt_id=%s",
        (attempt,),
    ).fetchone()
    assert row == (2, 1, 420, 15.0, [3, 3, 2, 2, 1, 0, 0]), row
print("detection DB write passed")
