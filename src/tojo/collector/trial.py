"""Optional, one-day trial. No data files, logs of records or HTTP retries."""

import json
import os
import socket
import stat
from datetime import datetime, time
from pathlib import Path
from threading import Event, Thread

import httpx

from tojo.timetable.calendar import JST, service_day

from .shadow import Shadow
from .static_plan import RequestBlocked, download, prepare

# A directory only this user can write, so other local users cannot stop or block the trial.
RUNTIME = Path(f"/tmp/tojo-shadow-{os.getuid()}")
STOP = RUNTIME / "stop"
STATUS = str(RUNTIME / "status.sock")


def _private(directory: Path):
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("unsafe runtime directory")


def _clear_stale(path: str):
    """Remove a socket left by a killed process. Refuse anything else or a live listener."""
    if not os.path.lexists(path):
        return
    if not stat.S_ISSOCK(os.lstat(path).st_mode):
        raise OSError("unexpected status path")
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(0.5)
        try:
            probe.connect(path)
        except (ConnectionRefusedError, FileNotFoundError):
            Path(path).unlink(missing_ok=True)
            return
    raise OSError("status socket in use")


def start(spec: str, key: str, deadline: datetime):
    if not spec:
        return None
    worker = Shadow()
    done = Event()

    def supervise():
        bound = False
        try:
            _private(Path(STATUS).parent)
            config = json.loads(spec)
            cutoff = time.fromisoformat(config["cutoff"])
            day = service_day(datetime.now(JST), cutoff)
            if config["day"] != day.isoformat():
                return

            def allowed():
                now = datetime.now(JST)
                return (
                    not done.is_set()
                    and not worker.blocked.is_set()
                    and not STOP.exists()
                    and now < deadline
                    and service_day(now, cutoff) == day
                )

            with httpx.Client(timeout=10, trust_env=False) as client:
                rail, rows = download(client, key, config["calendar"], allowed)
            network = prepare(rail, rows, day, config["calendar"], cutoff)
            if network.schedule.plan.version != config["version"] or not allowed():
                return
            _clear_stale(STATUS)
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(STATUS)
                bound = True
                Path(STATUS).chmod(0o600)
                server.listen(1)
                server.settimeout(0.5)
                worker.replace(network)
                while allowed():
                    try:
                        conn, _ = server.accept()
                    except TimeoutError:
                        continue
                    with conn:
                        conn.settimeout(0.5)
                        with worker.condition:
                            report = {
                                "counts": dict(worker.counts),
                                "groups": [[*k, v] for k, v in worker.groups.items()],
                            }
                        try:
                            conn.sendall(json.dumps(report).encode())
                        except OSError:
                            continue
        except RequestBlocked:
            worker.blocked.set()
        except Exception:  # noqa: BLE001 - keep errors and request credentials out of logs
            print("shadow setup unavailable", flush=True)
        finally:
            worker.close()
            if bound:
                Path(STATUS).unlink(missing_ok=True)

    thread = Thread(target=supervise, daemon=True)
    thread.start()
    return worker, done, thread


def stop(trial):
    if trial is not None:
        worker, done, thread = trial
        done.set()
        worker.close()
        thread.join(timeout=1)
