"""Sample Linux host counters without a dependency on the ODPT collector."""

import os
import shutil
import subprocess
import time
from pathlib import Path

INTERVAL = 30


def counters():
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    rx = tx = 0
    for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
        name, counts = line.split(":")
        if (Path("/sys/class/net") / name.strip() / "device").exists():
            fields = counts.split()
            rx += int(fields[0])
            tx += int(fields[8])
    return time.monotonic(), sum(cpu), cpu[3] + cpu[4], rx, tx


def metrics(before, after):
    start, total, idle, rx, tx = before
    end, ticks, waiting, received, sent = after
    cpu = 100 * (1 - (waiting - idle) / max(1, ticks - total))
    mem = {
        k: int(v.split()[0])
        for k, v in (line.split(":") for line in Path("/proc/meminfo").read_text().splitlines())
    }
    swap = mem["SwapTotal"]
    disk = shutil.disk_usage("/")
    return (
        round(min(100, max(0, cpu)), 3),
        100 * (1 - mem["MemAvailable"] / mem["MemTotal"]),
        100 * (1 - mem["SwapFree"] / swap) if swap else 0,
        100 * disk.used / (disk.used + disk.free),
        mem["MemAvailable"] * 1024,
        disk.free,
        *os.getloadavg(),
        round(max(0, received - rx) / (end - start)),
        round(max(0, sent - tx) / (end - start)),
        int(float(Path("/proc/uptime").read_text().split()[0])),
    )


def save(values):
    # Only numeric host counters enter this local psql session.
    if not all(type(v) in (float, int) for v in values):
        raise ValueError("invalid counter")
    sql = "INSERT INTO monitor.host_sample VALUES (now()," + ",".join(map(str, values)) + ");"
    sql += "DELETE FROM monitor.host_sample WHERE sampled_at < now() - interval '30 days';"
    subprocess.run(
        [
            "scripts/compose",
            "prod",
            "exec",
            "-T",
            "db",
            "psql",
            "-Xq",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "tojo_host",
            "-d",
            "tojo_prod",
        ],
        input=sql,
        text=True,
        check=True,
        timeout=15,
    )


if __name__ == "__main__":
    previous = counters()
    while True:
        time.sleep(max(0, previous[0] + INTERVAL - time.monotonic()))
        current = counters()
        save(metrics(previous, current))
        previous = current
