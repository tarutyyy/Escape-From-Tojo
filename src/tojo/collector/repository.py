import psycopg
from psycopg.types.json import Jsonb


def acquire(db):
    if not db.execute("SELECT pg_try_advisory_lock(170002)").fetchone()[0]:
        raise SystemExit("collector already running")
    db.execute("UPDATE monitor.attempt SET outcome='interrupted' WHERE outcome='pending'")


def connect(*, live=False):
    db = psycopg.connect(autocommit=True, connect_timeout=5)
    allowed = ("tojo_prod",) if live else ("tojo_dev", "tojo_test")
    if db.info.dbname not in allowed:
        db.close()
        raise SystemExit("collector mode does not match database")
    return db


def reserve(db, endpoint, scheduled):
    row = db.execute(
        """INSERT INTO monitor.attempt(endpoint,scheduled_at,started_at)
        VALUES (%s,%s,clock_timestamp()) ON CONFLICT DO NOTHING RETURNING id""",
        (endpoint, scheduled),
    ).fetchone()
    return row[0] if row else None


def finish(db, attempt, result, summary, service=None, detection=None, *, local=None):
    with db.transaction():
        updated = db.execute(
            """UPDATE monitor.attempt SET finished_at=%s, elapsed_ms=%s,
            http_date=%s,http_status=%s,outcome=%s,remaining_minute=%s,remaining_hour=%s,
            remaining_day=%s WHERE id=%s AND outcome='pending'""",
            (
                result.finished,
                result.elapsed_ms,
                result.http_date,
                result.status,
                result.outcome,
                *result.remaining,
                attempt,
            ),
        )
        if updated.rowcount != 1:
            raise RuntimeError("attempt no longer pending")
        if summary is not None:
            db.execute(
                """INSERT INTO observation.summary
                (attempt_id,total_rows,expired_rows,usable_rows,oldest_generated_at,
                 newest_generated_at,content_changed) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (attempt, *summary),
            )
        if service is not None:
            db.execute(
                """INSERT INTO observation.service
                (attempt_id,usable,excluded,generated_at,valid_until,delayed,max_delay_s,
                 announcement,signature,exclusion_counts) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (attempt, *service),
            )
        if detection is not None:
            db.execute(
                """INSERT INTO observation.detection
                (attempt_id,active,started,cleared,max_delay_s,latency_s,delay_bins,impact_v1)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    attempt,
                    *detection,
                    Jsonb({k: local[k] for k in ("groups", "excluded", "passages") if k in local})
                    if local is not None
                    else None,
                ),
            )
