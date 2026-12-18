"""Independent, opt-in one-minute sampler. Run one instance per host."""

import argparse
import hashlib
import json
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from tojo.notice import classify

JST = timezone(timedelta(hours=9))
URL = "https://www.tobu.co.jp/file/trainop/trainop.xml"
LIMIT = 256 * 1024


def extract(data):
    text = data.decode("utf-8")
    if "<!" in text or "\x00" in text:
        raise ValueError
    root = ET.fromstring(text)
    if root.tag != "rsp" or len(root) != 1 or root[0].tag != "info":
        raise ValueError
    nodes = list(root[0])
    lines = {}
    for line, desc in zip(nodes[::2], nodes[1::2], strict=True):
        name = (line.text or "").strip()
        if (
            (line.tag, desc.tag) != ("line", "description")
            or len(line)
            or len(desc)
            or not name
            or name in lines
        ):
            raise ValueError
        lines[name] = (desc.text or "").strip()
    body = lines.get("東上本線")
    if not body:
        raise ValueError
    return {"label": classify(body), "signature": hashlib.sha256(body.encode()).hexdigest()}


def sample(client, tick):
    row = {"api": "Site", "scheduled": tick, "rule": 1}
    try:
        with client.stream("GET", URL, params={"dt": tick * 1000}) as resp:
            row["status"] = resp.status_code
            row["headers"] = {
                k: resp.headers.get(k)
                for k in ("date", "age", "last-modified", "etag", "cache-control", "retry-after")
            }
            if resp.status_code != 200:
                return dict(row, outcome="http_error")
            age = int(resp.headers.get("age", "0"))
            ttl = re.search(r"\bmax-age=(\d+)", resp.headers.get("cache-control", ""))
            if age < 0 or (ttl and age > int(ttl[1])):
                return dict(row, outcome="stale")
            data = bytearray()
            for part in resp.iter_bytes(chunk_size=8192):
                data.extend(part)
                if len(data) > LIMIT:
                    raise ValueError
            return dict(row, outcome="ok", **extract(data))
    except httpx.HTTPError:
        return dict(row, outcome="network_error")
    except (ValueError, ET.ParseError):
        return dict(row, outcome="invalid")


def poll(db, client, now):
    tick = int(now.timestamp()) // 60 * 60
    with db:
        db.execute("delete from site where tick <= ?", (tick - 7 * 86400,))
        if 120 <= now.hour * 60 + now.minute < 270:
            return
        if not db.execute("insert or ignore into site values (?,NULL)", (tick,)).rowcount:
            return
    row = sample(client, tick)
    row["time"] = datetime.now(JST).isoformat()
    with db:
        db.execute("update site set payload=? where tick=?", (json.dumps(row), tick))
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["once", "run", "export"])
    parser.add_argument("--db", type=Path, default=Path("data/site.sqlite"))
    args = parser.parse_args()
    if args.mode == "export":
        with sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True) as db:
            for (payload,) in db.execute(
                "select payload from site where payload is not null and tick>? order by tick",
                (time.time() - 7 * 86400,),
            ):
                print(payload)
        return
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db) as db, httpx.Client(timeout=5, trust_env=False) as client:
        db.execute("create table if not exists site(tick integer primary key,payload text)")
        paused = args.db.with_name("paused")
        heartbeat = args.db.with_name("heartbeat")
        failures = 0
        while True:
            if paused.exists():
                if args.mode == "once":
                    return 78
                time.sleep(60)
                continue
            if args.mode == "run":
                heartbeat.touch()
            now = datetime.now(JST)
            row = poll(db, client, now)
            if row:
                print(row["time"], row["outcome"], row.get("label", ""), flush=True)
                if row.get("status") in (401, 403, 429) or row.get("headers", {}).get(
                    "retry-after"
                ):
                    paused.write_text("Check HTTP status and Retry-After before resuming.\n")
                    if args.mode == "once":
                        return 78
                    continue
                failures = 0 if row["outcome"] == "ok" else failures + 1
                if failures >= 5:
                    paused.write_text("Five consecutive failures. Check logs.\n")
                    continue
            if args.mode == "once":
                return int(bool(row and failures))
            time.sleep(max(1, (int(time.time()) // 60 + 2**failures) * 60 + 5 - time.time()))


if __name__ == "__main__":
    raise SystemExit(main())
