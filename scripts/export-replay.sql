-- Export stored counts as JSON lines for `python -m tojo.reporter.replay`.
-- Run as the read-only role: psql -X -At -f scripts/export-replay.sql | uv run python -m tojo.reporter.replay
SELECT row FROM (
    SELECT d.finished_at AS at,
           json_build_object('api', 'Train', 'time', d.finished_at,
                             'generated', s.generated_at, 'bins', d.delay_bins)::text AS row
    FROM dashboard.detection d
    LEFT JOIN dashboard.service s ON s.endpoint = 'Train' AND s.observed_at = d.finished_at
    WHERE d.finished_at IS NOT NULL
  UNION ALL
    SELECT observed_at,
           json_build_object('api', 'TrainInformation', 'time', observed_at,
                             'label', announcement)::text
    FROM dashboard.service
    WHERE endpoint = 'TrainInformation' AND outcome IN ('ok', 'empty')
) x ORDER BY at;
