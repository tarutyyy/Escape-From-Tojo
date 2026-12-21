-- Dev only: synthetic response times for the dashboard
DO $$
BEGIN
    IF current_database() <> 'tojo_dev' THEN
        RAISE EXCEPTION 'requires tojo_dev';
    END IF;
END $$;
INSERT INTO monitor.attempt(endpoint, scheduled_at, started_at, finished_at,
                            elapsed_ms, http_status, outcome)
SELECT ep, t, t, t + ms * interval '1 millisecond', ms, 200, 'ok'
FROM generate_series(0,29) n
CROSS JOIN (VALUES ('Train', 80), ('TrainInformation', 40)) e(ep,base)
CROSS JOIN LATERAL (
    SELECT date_trunc('minute',now()) - (n+1)*interval '1 minute' AS t,
           base + (n*17 % 37) AS ms
) x ON CONFLICT DO NOTHING;

-- Synthetic detection counts: a delay episode from minute 10 to 20 of the window
INSERT INTO observation.detection(attempt_id,active,started,cleared,max_delay_s,latency_s)
SELECT id, CASE WHEN n BETWEEN 10 AND 19 THEN 1 + (n > 14)::int ELSE 0 END,
       (n = 10)::int + (n = 15)::int, (n = 20)::int * 2,
       CASE WHEN n BETWEEN 10 AND 19 THEN 300 + (n - 10) * 40 END,
       CASE WHEN n IN (10,15) THEN 15 END
FROM (SELECT id, row_number() OVER (ORDER BY scheduled_at) - 1 AS n
      FROM monitor.attempt WHERE endpoint = 'Train') x
ON CONFLICT DO NOTHING;
