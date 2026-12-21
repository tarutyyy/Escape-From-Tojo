"""Verify local Grafana provisioning and PostgreSQL read-only access."""

from pathlib import Path

import httpx
import psycopg

settings = dict(line.split("=", 1) for line in Path(".env.dev").read_text().splitlines())
with psycopg.connect(
    host="127.0.0.1",
    port=15432,
    dbname="tojo_dev",
    user="tojo_reader",
    password=settings["TOJO_READER_PASSWORD"],
) as db:
    print("Rows:", db.execute("SELECT count(*) FROM dashboard.poll").fetchone()[0])
    assert not db.execute("SELECT has_schema_privilege('monitor', 'USAGE')").fetchone()[0]

with httpx.Client(
    base_url="http://127.0.0.1:13000",
    auth=("admin", settings["TOJO_GRAFANA_PASSWORD"]),
    trust_env=False,
) as api:
    print("Grafana:", api.get("/api/health").raise_for_status().json()["version"])
    result = api.get("/api/datasources/uid/tojo-pg/health")
    print(result.status_code, result.json().get("status"))
    result.raise_for_status()
    for uid in ("tojo-monitor", "tojo-detection"):
        dashboard = api.get(f"/api/dashboards/uid/{uid}").raise_for_status().json()["dashboard"]
        for panel in dashboard["panels"]:
            query = dict(panel["targets"][0], datasource=panel["datasource"])
            response = api.post(
                "/api/ds/query",
                json={"from": "now-6h", "to": "now", "queries": [query]},
            ).raise_for_status()
            results = response.json()["results"]["A"]
            assert "error" not in results
            print(
                "Time series fields:", [f["name"] for f in results["frames"][0]["schema"]["fields"]]
            )
