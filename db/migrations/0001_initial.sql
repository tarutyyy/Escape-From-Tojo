-- PostgreSQL 17 / 空の検証用DBで実行
CREATE SCHEMA monitor;
CREATE SCHEMA observation;
CREATE SCHEMA dashboard;

CREATE TABLE monitor.attempt (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    endpoint text NOT NULL CHECK (endpoint IN ('Train','TrainInformation')),
    scheduled_at timestamptz NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    elapsed_ms integer CHECK (elapsed_ms >= 0),
    http_date timestamptz,
    http_status smallint CHECK (http_status BETWEEN 100 AND 599),
    outcome text NOT NULL DEFAULT 'pending'
        CHECK (outcome IN ('pending','ok','empty','invalid','http_error',
                           'timeout','network_error','interrupted')),
    remaining_minute integer CHECK (remaining_minute >= 0),
    remaining_hour integer CHECK (remaining_hour >= 0),
    remaining_day integer CHECK (remaining_day >= 0),
    UNIQUE (endpoint, scheduled_at),
    CHECK ((outcome IN ('pending','interrupted')) = (finished_at IS NULL)),
    CHECK ((finished_at IS NULL) = (elapsed_ms IS NULL)),
    CHECK (CASE
        WHEN outcome IN ('ok','empty','invalid') THEN
            http_status IS NOT NULL AND http_status BETWEEN 200 AND 299
        WHEN outcome = 'http_error' THEN
            http_status IS NOT NULL AND http_status NOT BETWEEN 200 AND 299
        ELSE true END)
);
CREATE INDEX attempt_time ON monitor.attempt (scheduled_at);

-- 実データの保存条件を確認するまで書き込み権限を与えない
CREATE TABLE observation.summary (
    attempt_id bigint PRIMARY KEY REFERENCES monitor.attempt(id) ON DELETE CASCADE,
    total_rows integer NOT NULL CHECK (total_rows >= 0),
    expired_rows integer NOT NULL CHECK (expired_rows BETWEEN 0 AND total_rows),
    usable_rows integer NOT NULL CHECK (usable_rows BETWEEN 0 AND total_rows - expired_rows),
    oldest_generated_at timestamptz,
    newest_generated_at timestamptz,
    content_changed boolean,
    CHECK ((usable_rows = 0) = (oldest_generated_at IS NULL)),
    CHECK ((usable_rows = 0) = (newest_generated_at IS NULL)),
    CHECK (oldest_generated_at <= newest_generated_at),
    CHECK (usable_rows > 0 OR content_changed IS NULL)
);

CREATE VIEW dashboard.poll AS
WITH sample AS (
    SELECT a.*, s.*,
        lag(a.finished_at) OVER w AS prev_finished,
        lag(s.newest_generated_at) OVER w AS prev_generated
    FROM monitor.attempt a LEFT JOIN observation.summary s ON s.attempt_id = a.id
    WINDOW w AS (PARTITION BY a.endpoint ORDER BY a.scheduled_at)
)
SELECT *,
    extract(epoch FROM finished_at - newest_generated_at) AS newest_age_s,
    extract(epoch FROM finished_at - oldest_generated_at) AS oldest_age_s,
    CASE WHEN content_changed IS NOT NULL THEN
        extract(epoch FROM newest_generated_at - prev_generated) END AS generation_step_s,
    CASE WHEN content_changed IS NOT NULL THEN
        extract(epoch FROM finished_at - prev_finished) END AS comparison_window_s
FROM sample;

-- 比較できない取得や長い空白をまたいで変化間隔を算出しない
CREATE VIEW dashboard.changes AS
WITH segments AS (
    SELECT *, count(*) FILTER (WHERE content_changed IS NULL) OVER
        (PARTITION BY endpoint ORDER BY scheduled_at) AS segment
    FROM dashboard.poll
)
SELECT endpoint, scheduled_at, finished_at, comparison_window_s,
    extract(epoch FROM finished_at - lag(finished_at) OVER
        (PARTITION BY endpoint, segment ORDER BY scheduled_at)) AS interval_s
FROM segments WHERE content_changed;
