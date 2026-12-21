-- One row per successful Train poll. Counts only: train identifiers are never stored.
CREATE TABLE observation.detection (
    attempt_id bigint PRIMARY KEY REFERENCES monitor.attempt(id) ON DELETE CASCADE,
    dataset_id text NOT NULL REFERENCES observation.dataset,
    active integer NOT NULL CHECK (active >= 0),
    started integer NOT NULL CHECK (started >= 0),
    cleared integer NOT NULL CHECK (cleared >= 0),
    max_delay_s bigint CHECK (max_delay_s >= 0),
    latency_s real CHECK (latency_s >= 0),
    CHECK ((started = 0) = (latency_s IS NULL)),
    CHECK ((active = 0) = (max_delay_s IS NULL))
);
CREATE INDEX detection_dataset_idx ON observation.detection(dataset_id);
GRANT INSERT ON observation.detection TO tojo_collector;

-- Same guard as observation.service: the dataset must still be enabled.
CREATE TRIGGER assign_dataset BEFORE INSERT ON observation.detection
FOR EACH ROW EXECUTE FUNCTION observation.assign_dataset();

CREATE OR REPLACE FUNCTION observation.retire_dataset(target text) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE removed bigint; more bigint;
BEGIN
    UPDATE observation.dataset SET stop_at=least(stop_at,clock_timestamp()) WHERE id=target;
    IF NOT FOUND THEN RAISE EXCEPTION 'unknown dataset'; END IF;
    DELETE FROM observation.service WHERE dataset_id=target;
    GET DIAGNOSTICS removed = ROW_COUNT;
    DELETE FROM observation.detection WHERE dataset_id=target;
    GET DIAGNOSTICS more = ROW_COUNT;
    RETURN removed + more;
END $$;

CREATE VIEW dashboard.detection AS
SELECT a.scheduled_at, a.finished_at, d.active, d.started, d.cleared, d.max_delay_s, d.latency_s
FROM observation.detection d JOIN monitor.attempt a ON a.id = d.attempt_id
WHERE now() < timestamptz '2027-03-12 00:00+09';
