-- One aggregate per observed location and direction. NULL means not recorded.
-- The existing detection dataset trigger, transaction and deletion apply.
ALTER TABLE observation.detection ADD COLUMN impact_v1 jsonb
    CHECK (impact_v1 IS NULL OR (
        jsonb_typeof(impact_v1) = 'object'
        AND impact_v1 ?& ARRAY['groups','excluded']
        AND jsonb_typeof(impact_v1->'groups') = 'array'
        AND jsonb_typeof(impact_v1->'excluded') = 'number'
    ));

CREATE VIEW dashboard.local_impact AS
SELECT a.finished_at, d.impact_v1
FROM observation.detection d
JOIN monitor.attempt a ON a.id=d.attempt_id
JOIN observation.dataset ds ON ds.id=d.dataset_id
WHERE a.endpoint='Train' AND ds.operator_id='Tobu' AND ds.endpoint='Train'
  AND now()<ds.stop_at AND d.impact_v1 IS NOT NULL;

CREATE INDEX attempt_train_finished ON monitor.attempt(finished_at)
WHERE endpoint='Train';
