-- Export stored counts as JSON lines for `python -m tojo.reporter.accuracy`.
-- Read-only: psql -X -At -U tojo_reader -d tojo_prod < scripts/export-accuracy.sql
-- Starts at the first stored detection. Failed polls are included because they reset state.
SELECT row FROM (
    SELECT s.observed_at AS at,
           json_build_object('api', 'Train', 'time', s.observed_at, 'outcome', s.outcome,
                             'generated', s.generated_at, 'usable', s.usable,
                             'excluded', s.excluded, 'active', d.active, 'started', d.started,
                             'max', d.max_delay_s, 'latency', d.latency_s)::text AS row
    FROM dashboard.service s
    LEFT JOIN dashboard.detection d ON d.finished_at = s.observed_at
    WHERE s.endpoint = 'Train'
  UNION ALL
    SELECT observed_at,
           json_build_object('api', 'TrainInformation', 'time', observed_at, 'outcome', outcome,
                             'label', announcement)::text
    FROM dashboard.service
    WHERE endpoint = 'TrainInformation'
) x
WHERE at >= (SELECT min(finished_at) FROM dashboard.detection)
ORDER BY at;
