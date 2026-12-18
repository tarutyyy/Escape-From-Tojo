CREATE TABLE observation.service (
    attempt_id bigint PRIMARY KEY REFERENCES monitor.attempt(id) ON DELETE CASCADE,
    usable integer NOT NULL CHECK (usable >= 0),
    excluded integer NOT NULL CHECK (excluded >= 0),
    generated_at timestamptz,
    valid_until timestamptz,
    delayed integer CHECK (delayed BETWEEN 0 AND usable),
    max_delay_s bigint CHECK (max_delay_s >= 0),
    announcement text,
    signature text,
    CHECK ((delayed IS NULL) = (max_delay_s IS NULL)),
    CHECK ((announcement IS NULL) = (signature IS NULL)),
    CHECK ((usable = 0) = (generated_at IS NULL)),
    CHECK ((usable = 0) = (valid_until IS NULL)),
    CHECK (num_nonnulls(delayed,announcement) = CASE WHEN usable=0 THEN 0 ELSE 1 END)
);
GRANT USAGE ON SCHEMA observation TO tojo_collector;
GRANT INSERT ON observation.service TO tojo_collector;

CREATE VIEW dashboard.service AS
WITH samples AS (
    SELECT a.endpoint,a.outcome,coalesce(a.finished_at,a.started_at) AS observed_at,
        s.*,lag(s.signature) OVER w AS prior,lag(a.finished_at) OVER w AS prior_time
    FROM monitor.attempt a LEFT JOIN observation.service s ON s.attempt_id=a.id
    WHERE a.outcome <> 'pending'
    WINDOW w AS (PARTITION BY a.endpoint ORDER BY a.scheduled_at)
)
SELECT endpoint,outcome,observed_at,usable,excluded,generated_at,valid_until,
       delayed,max_delay_s,announcement,
       CASE WHEN announcement IS NOT NULL AND prior IS NOT NULL
             AND observed_at-prior_time BETWEEN interval '0s' AND interval '45s'
             THEN signature <> prior END AS changed
FROM samples WHERE now() < timestamptz '2027-03-12 00:00+09';
