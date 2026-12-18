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
