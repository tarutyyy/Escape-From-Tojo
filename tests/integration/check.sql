-- テストDB内の既存行を検証中だけ除外し、最後にロールバックする。
BEGIN;
DO $$ BEGIN IF current_database() <> 'tojo_test' THEN RAISE EXCEPTION 'test DB required'; END IF; END $$;
DELETE FROM monitor.attempt;
INSERT INTO monitor.attempt(endpoint, scheduled_at, started_at, finished_at,
                            elapsed_ms, http_status, outcome)
SELECT ep, t, t, t + interval '100 milliseconds', 100,
       CASE WHEN n=4 THEN 429 ELSE 200 END,
       CASE WHEN n=4 THEN 'http_error' WHEN n=6 THEN 'empty' ELSE 'ok' END
FROM generate_series(0,6) n
CROSS JOIN (VALUES ('Train'),('TrainInformation')) e(ep)
CROSS JOIN LATERAL (SELECT timestamptz '2026-12-16 08:00+09'
                    + n * interval '30 seconds' AS t) x;

INSERT INTO observation.summary
SELECT id, 3, 1, 2, date_trunc('minute',scheduled_at) - interval '20 seconds',
       date_trunc('minute',scheduled_at),
       CASE WHEN extract(epoch FROM scheduled_at)::int % 180 IN (30,60,90)
            THEN true END
FROM monitor.attempt WHERE outcome='ok' AND endpoint='Train';
INSERT INTO observation.summary(attempt_id,total_rows,expired_rows,usable_rows)
SELECT id,0,0,0 FROM monitor.attempt WHERE outcome='empty' AND endpoint='Train';

DO $$
BEGIN
    ASSERT (SELECT count(*) FROM dashboard.poll) = 14;
    ASSERT (SELECT count(*) FROM dashboard.changes WHERE interval_s=30) = 2;
    ASSERT (SELECT count(*) FROM dashboard.poll WHERE generation_step_s=0 AND content_changed) = 2;
    ASSERT (SELECT max(newest_age_s) FROM dashboard.poll) = 30.1;
    ASSERT NOT EXISTS (SELECT FROM dashboard.poll WHERE outcome='empty' AND newest_age_s IS NOT NULL);
    ASSERT NOT EXISTS (SELECT FROM dashboard.poll WHERE endpoint='TrainInformation' AND attempt_id IS NOT NULL);
    BEGIN
        UPDATE observation.summary SET expired_rows=total_rows WHERE usable_rows>0;
        RAISE EXCEPTION 'invalid count accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
ROLLBACK;
