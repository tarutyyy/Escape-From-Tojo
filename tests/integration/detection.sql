BEGIN;
DO $$ BEGIN IF current_database() <> 'tojo_test' THEN RAISE EXCEPTION 'test DB required'; END IF; END $$;
SET LOCAL ROLE tojo_collector;
WITH a AS (
 INSERT INTO monitor.attempt(endpoint,scheduled_at,started_at)
 VALUES ('Train',now(),now()) RETURNING id
)
INSERT INTO observation.detection(attempt_id,active,started,cleared,max_delay_s,latency_s)
SELECT id,2,1,0,420,15 FROM a;
RESET ROLE;
DO $$ BEGIN
 ASSERT (SELECT dataset_id FROM observation.detection)='tobu__r_train_location';
 ASSERT (SELECT active FROM dashboard.detection)=2;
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
END $$;
ROLLBACK;
