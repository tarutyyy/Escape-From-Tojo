BEGIN;
DO $$ BEGIN IF current_database() <> 'tojo_test' THEN RAISE EXCEPTION 'test DB required'; END IF; END $$;
WITH added AS (
  INSERT INTO monitor.attempt(endpoint,scheduled_at,started_at,finished_at,http_status,elapsed_ms,outcome)
  SELECT 'TrainInformation',t,t,t,200,0,'ok'
  FROM generate_series(0,4) AS n
  CROSS JOIN LATERAL (SELECT timestamptz '2026-01-01 00:00+09' + n*interval '30s' AS t) x
  RETURNING id,started_at
)
INSERT INTO observation.service(attempt_id,usable,excluded,generated_at,valid_until,announcement,signature)
SELECT id,1,0,started_at,started_at+interval '5min','同じ分類',
       CASE WHEN started_at < timestamptz '2026-01-01 00:01+09' THEN 'a' ELSE 'b' END
FROM added WHERE started_at <> timestamptz '2026-01-01 00:01:30+09';
DO $$
BEGIN
  ASSERT (SELECT array_agg(changed ORDER BY observed_at) FROM dashboard.service
    WHERE endpoint='TrainInformation' AND observed_at BETWEEN timestamptz '2026-01-01 00:00+09'
    AND timestamptz '2026-01-01 00:02+09') IS NOT DISTINCT FROM
    ARRAY[NULL,false,true,NULL,NULL]::boolean[];
END $$;
ROLLBACK;
