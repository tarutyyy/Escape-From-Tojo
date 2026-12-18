BEGIN;
DO $$ BEGIN IF current_database() <> 'tojo_test' THEN RAISE EXCEPTION 'test DB required'; END IF; END $$;
SET LOCAL ROLE tojo_collector;
WITH a AS (
 INSERT INTO monitor.attempt(endpoint,scheduled_at,started_at)
 VALUES ('Train',now(),now()),('TrainInformation',now(),now()) RETURNING id
)
INSERT INTO observation.service(attempt_id,usable,excluded) SELECT id,0,0 FROM a;
RESET ROLE;
SELECT observation.retire_dataset('tobu__r_train_location');
DO $$ BEGIN
 ASSERT NOT EXISTS (SELECT FROM observation.service WHERE dataset_id='tobu__r_train_location');
 ASSERT EXISTS (SELECT FROM observation.service WHERE dataset_id='tobu__r_train_status');
 BEGIN
   INSERT INTO observation.service(attempt_id,usable,excluded)
   SELECT id,0,0 FROM monitor.attempt WHERE scheduled_at=now() AND endpoint='Train';
   RAISE EXCEPTION 'retired dataset accepted';
 EXCEPTION WHEN no_data_found THEN NULL;
 END;
END $$;
ROLLBACK;
