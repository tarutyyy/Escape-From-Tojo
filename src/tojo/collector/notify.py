"""Opt-in Discord notification of line-level delay changes.

One message when the line crosses the alert threshold, one when no train has been
delayed for ``HOLD``. Live starts include scheduled alternatives. Sending runs
on its own thread so a slow or failing webhook cannot delay polling.
"""

import os
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from queue import Full, Queue
from threading import Thread

import httpx

from .detour_notice import alternatives

DETOUR_TIMEOUT = 4.0

ENV = "TOJO_DISCORD_WEBHOOK_URL"
PREFIX = "https://discord.com/api/webhooks/"
HOLD = timedelta(minutes=5)  # quiet time before announcing recovery, to avoid flapping


class LineAlert:
    """Turn per-poll detection counts into at most one message per state change."""

    def __init__(self, single_seconds: int = 360):
        self.single_seconds = single_seconds
        self.alerting = False
        self.clear_since = None

    def update(self, active: int, max_delay: int | None, at: datetime) -> str | None:
        if active:
            self.clear_since = None
            if self.alerting or (active < 2 and (max_delay or 0) < self.single_seconds):
                return None
            self.alerting = True
            return f"東上線で遅延を検知しました（{active}本、最大約{max_delay // 60}分）"
        if not self.alerting:
            return None
        self.clear_since = self.clear_since or at
        if at - self.clear_since < HOLD:
            return None
        self.alerting = False
        self.clear_since = None
        return "東上線で遅延を検知中の列車がなくなりました"

    def gap(self):
        """Call after a failed or skipped poll: the quiet time is no longer continuous."""
        self.clear_since = None


class Discord:
    """Best-effort webhook sender. The URL is a secret and is never logged."""

    def __init__(self, url: str, client: httpx.Client | None = None, label: str = ""):
        if not url.startswith(PREFIX):
            raise ValueError("not a Discord webhook URL")
        self._url = url
        self._client = client or httpx.Client(timeout=5, trust_env=False)
        self._label = label
        self._queue = Queue(maxsize=10)
        self._thread = Thread(target=self._run, daemon=True)
        self._thread.start()

    def send(self, message: str, *, detour_at: datetime | None = None):
        try:
            self._queue.put_nowait((self._label + message, detour_at))
        except Full:
            print("notify dropped: queue full", flush=True)

    def post(self, message: str) -> bool:
        try:
            response = self._client.post(
                self._url, json={"content": message, "allowed_mentions": {"parse": []}}
            )
        except httpx.HTTPError as exc:
            print("notify failed:", type(exc).__name__, flush=True)
            return False
        if not response.is_success:
            print("notify failed: HTTP", response.status_code, flush=True)
        return response.is_success

    def _run(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            while (item := self._queue.get()) is not None:
                message, at = item
                if at is not None:
                    # Keep the original alert deliverable even if JR is slow or changes HTML.
                    future = pool.submit(alternatives, at)
                    done, _ = wait([future], timeout=DETOUR_TIMEOUT)
                    if done and future.exception() is None:
                        message += "\n" + future.result()
                    else:
                        reason = type(future.exception()).__name__ if done else "timeout"
                        future.cancel()
                        print("detour unavailable:", reason, flush=True)
                        message += "\nJR迂回候補：時刻表を取得できませんでした。"
                self.post(message)

    def close(self, timeout: float = 10):
        """Flush queued messages, waiting at most about ``timeout`` seconds."""
        try:
            self._queue.put(None, timeout=timeout)
        except Full:
            return
        self._thread.join(timeout)


class Notifier:
    def __init__(self, sender, *, live: bool = False):
        self.live = live
        self.sender = sender
        self.primary = LineAlert(360)
        self.shadow = LineAlert(420)
        self.started = None

    def update(self, active: int, max_delay: int | None, at: datetime):
        # Both rules share the same recovery condition. A shadow episode
        # therefore always belongs to the current primary episode.
        for rule in (self.primary, self.shadow):
            message = rule.update(active, max_delay, at)
            if not message:
                continue
            if rule is self.primary and rule.alerting:
                self.started = at
            event = "start" if rule.alerting else "clear"
            print(
                f"alert_compare {self.started.isoformat()} {rule.single_seconds} "
                f"{event} {at.isoformat()} {active} {max_delay or 0}",
                flush=True,
            )
            if rule is self.primary:
                if self.live and rule.alerting:
                    self.sender.send(message, detour_at=at)
                else:
                    self.sender.send(message)

    def gap(self):
        self.primary.gap()
        self.shadow.gap()

    def close(self):
        self.sender.close()


def from_env(live: bool) -> Notifier | None:
    """Return None when unset. A bad setting must not stop collection."""
    url = os.environ.get(ENV, "").strip()
    if not url:
        return None
    try:
        return Notifier(Discord(url, label="" if live else "【デモ】"), live=live)
    except ValueError:
        print("notify disabled: invalid webhook URL", flush=True)
        return None
