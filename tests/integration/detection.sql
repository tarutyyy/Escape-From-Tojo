BEGIN;
DO $$ BEGIN IF current_database() <> 'tojo_test' THEN RAISE EXCEPTION 'test DB required'; END IF; END $$;
DELETE FROM monitor.attempt;
SET LOCAL ROLE tojo_collector;
WITH a AS (
 INSERT INTO monitor.attempt(endpoint,scheduled_at,started_at,finished_at,outcome,elapsed_ms,http_status)
 VALUES ('Train',now(),now(),now(),'ok',0,200) RETURNING id
)
INSERT INTO observation.detection(attempt_id,active,started,cleared,max_delay_s,latency_s,delay_bins,impact_v1)
SELECT id,2,1,0,420,15,'{3,3,2,2,1,0,0}', '{"groups":[[-1,12,12,2,2,2,420,123]],"excluded":0}' FROM a;
SET LOCAL ROLE tojo_reader;
DO $$ BEGIN
 ASSERT (SELECT impact_v1->'groups'->0->>6 FROM dashboard.local_impact)='420';
END $$;
RESET ROLE;
DO $$ BEGIN
 ASSERT (SELECT dataset_id FROM observation.detection)='tobu__r_train_location';
 ASSERT (SELECT active FROM dashboard.detection)=2;
 ASSERT (SELECT delay_bins[5] FROM dashboard.detection)=1;
 BEGIN
   UPDATE observation.detection SET delay_bins='{1,2}';
   RAISE EXCEPTION 'wrong bin count accepted';
 EXCEPTION WHEN check_violation THEN NULL;
 END;
 BEGIN
   UPDATE observation.detection SET max_delay_s=NULL;
   RAISE EXCEPTION 'active without delay accepted';
 EXCEPTION WHEN check_violation THEN NULL;
 END;
 BEGIN
   UPDATE observation.detection SET latency_s=-1;
   RAISE EXCEPTION 'negative latency accepted';
 EXCEPTION WHEN check_violation THEN NULL;
 END;
END $$;
SELECT observation.retire_dataset('tobu__r_train_location');
DO $$ BEGIN
 ASSERT NOT EXISTS (SELECT FROM observation.detection);
 ASSERT NOT EXISTS (SELECT FROM dashboard.local_impact);
END $$;
ROLLBACK;
