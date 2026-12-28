-- Export inbound passages between みずほ台 and 池袋 for `python -m tojo.reporter.route`.
-- Read-only: psql -X -At -U tojo_reader -d tojo_prod < scripts/export-route.sql
-- Station numbers follow tojo.collector.impact (池袋 0 ... みずほ台 15); -1 is inbound.
SELECT row FROM (
    SELECT finished_at AS at,
           json_build_object(
               'api', 'Train', 'time', finished_at,
               'passages', jsonb_path_query_array(
                   impact_v1, 'strict $.passages[*] ? (@[0] == -1 && @[1] <= 15)'),
               'groups', jsonb_path_query_array(
                   impact_v1, 'strict $.groups[*] ? (@[0] == -1 && @[1] <= 15)'))::text AS row
    FROM dashboard.local_impact WHERE impact_v1 ? 'passages'
  UNION ALL
    SELECT observed_at,
           json_build_object('api', 'TrainInformation', 'time', observed_at,
                             'label', announcement)::text
    FROM dashboard.service
    WHERE endpoint = 'TrainInformation' AND outcome IN ('ok', 'empty')
      AND observed_at >= (SELECT min(finished_at) FROM dashboard.local_impact
                          WHERE impact_v1 ? 'passages')
) x ORDER BY at;
