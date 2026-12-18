CREATE TABLE monitor.host_sample (
  sampled_at timestamptz PRIMARY KEY,
  cpu_pct real NOT NULL CHECK (cpu_pct BETWEEN 0 AND 100),
  ram_pct real NOT NULL,
  swap_pct real NOT NULL,
  disk_pct real NOT NULL,
  available_bytes bigint NOT NULL,
  disk_free_bytes bigint NOT NULL,
  load1 real NOT NULL,
  load5 real NOT NULL,
  load15 real NOT NULL,
  rx_bps bigint NOT NULL,
  tx_bps bigint NOT NULL,
  uptime_s bigint NOT NULL
);
CREATE VIEW dashboard.host AS SELECT * FROM monitor.host_sample;
CREATE ROLE tojo_host LOGIN;
GRANT USAGE ON SCHEMA monitor TO tojo_host;
GRANT INSERT, DELETE, SELECT(sampled_at) ON monitor.host_sample TO tojo_host;
