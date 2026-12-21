-- Trains per cumulative delay class: delay_bins[i] = trains delayed by at least the i-th
-- threshold (60,120,180,300,420,600,900 s). Counts only; NULL for rows written earlier.
ALTER TABLE observation.detection ADD COLUMN delay_bins integer[]
    CHECK (array_length(delay_bins, 1) = 7 AND 0 <= ALL (delay_bins));

CREATE OR REPLACE VIEW dashboard.detection AS
SELECT a.scheduled_at, a.finished_at, d.active, d.started, d.cleared, d.max_delay_s, d.latency_s,
       d.delay_bins
FROM observation.detection d JOIN monitor.attempt a ON a.id = d.attempt_id
WHERE now() < timestamptz '2027-03-12 00:00+09';
