-- Only Tobu Tojo is accepted by the current collector.
CREATE TABLE observation.dataset (
    id text PRIMARY KEY,
    operator_id text NOT NULL,
    endpoint text NOT NULL,
    license text NOT NULL CHECK (license IN ('cc0','cc_by_4','odpt_basic','odpt_challenge')),
    stop_at timestamptz,
    UNIQUE(operator_id,endpoint),
    CHECK (license <> 'odpt_challenge' OR stop_at IS NOT NULL)
);
INSERT INTO observation.dataset VALUES
 ('tobu__r_train_location','Tobu','Train','odpt_challenge','2027-03-12 00:00+09'),
 ('tobu__r_train_status','Tobu','TrainInformation','odpt_challenge','2027-03-12 00:00+09');

ALTER TABLE observation.service ADD COLUMN dataset_id text REFERENCES observation.dataset;
UPDATE observation.service s SET dataset_id=d.id
FROM monitor.attempt a JOIN observation.dataset d ON d.endpoint=a.endpoint
WHERE s.attempt_id=a.id AND d.operator_id='Tobu';
ALTER TABLE observation.service ALTER COLUMN dataset_id SET NOT NULL;
CREATE INDEX service_dataset_idx ON observation.service(dataset_id);

CREATE FUNCTION observation.assign_dataset() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    SELECT d.id INTO STRICT NEW.dataset_id
    FROM monitor.attempt a JOIN observation.dataset d ON d.endpoint=a.endpoint
    WHERE a.id=NEW.attempt_id AND d.operator_id='Tobu'
      AND (d.stop_at IS NULL OR d.stop_at>clock_timestamp())
    FOR SHARE OF d;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION observation.assign_dataset() FROM PUBLIC;
CREATE TRIGGER assign_dataset BEFORE INSERT ON observation.service
FOR EACH ROW EXECUTE FUNCTION observation.assign_dataset();

-- Owner only. Retain the disabled registry entry to block new writes.
CREATE FUNCTION observation.retire_dataset(target text) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE removed bigint;
BEGIN
    UPDATE observation.dataset SET stop_at=least(stop_at,clock_timestamp()) WHERE id=target;
    IF NOT FOUND THEN RAISE EXCEPTION 'unknown dataset'; END IF;
    DELETE FROM observation.service WHERE dataset_id=target;
    GET DIAGNOSTICS removed = ROW_COUNT;
    RETURN removed;
END $$;
REVOKE ALL ON FUNCTION observation.retire_dataset(text) FROM PUBLIC;
