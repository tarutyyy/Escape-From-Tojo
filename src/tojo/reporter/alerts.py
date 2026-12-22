"""Compare paired notification decisions from journalctl -o cat on stdin."""

import sys
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))


def report(lines):
    episodes = {}
    for line in lines:
        if not line.startswith("alert_compare "):
            continue
        _, key, seconds, event, at, _, _ = line.split()
        episodes.setdefault(key, {})[seconds, event] = datetime.fromisoformat(at).astimezone(JST)

    both = only = pending = 0
    print("6分開始(JST)          7分開始(JST)          差(秒)  解消(JST)")
    for events in episodes.values():
        start = events.get(("360", "start"))
        if not start:
            continue  # journal window began mid-episode
        shadow = events.get(("420", "start"))
        end = events.get(("360", "clear"))
        if shadow:
            both += 1
        elif end:
            only += 1
        else:
            pending += 1
        lag = str(round((shadow - start).total_seconds())) if shadow else "-"
        fmt = "%Y-%m-%d %H:%M:%S"
        print(
            start.strftime(fmt),
            shadow.strftime(fmt) if shadow else "-".ljust(19),
            lag.rjust(6),
            end.strftime(fmt) if end else "未確認",
            sep="  ",
        )
    print(f"両方={both} 6分のみ(解消済み)={only} 7分到達未確定={pending}")


if __name__ == "__main__":
    report(sys.stdin)
