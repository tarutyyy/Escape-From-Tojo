"""Opt-in Discord notification of line-level delay changes.

One message when the line crosses the alert threshold, one each time the maximum delay
reaches a higher ``LEVELS`` step, and one when no train has been delayed for ``HOLD``.
Messages carry counts only, never train identifiers. Sending runs on its own thread so a
slow or failing webhook cannot delay polling.
"""

import os
from datetime import datetime, timedelta
from queue import Full, Queue
from threading import Thread

import httpx

ENV = "TOJO_DISCORD_WEBHOOK_URL"
PREFIX = "https://discord.com/api/webhooks/"
HOLD = timedelta(minutes=5)  # quiet time before announcing recovery, to avoid flapping
LEVELS = (900, 1800, 3600)  # seconds; announce worsening once per step


class LineAlert:
    """Turn per-poll detection counts into at most one message per state change."""

    def __init__(self, single_seconds: int = 360):
        self.single_seconds = single_seconds
        self.alerting = False
        self.clear_since = None
        self.event = None  # "start", "worse" or "clear": what the last message announced
        self.level = 0  # LEVELS steps already announced
        self.mild_since = None

    def update(self, active: int, max_delay: int | None, at: datetime) -> str | None:
        if active:
            self.clear_since = None
            if self.alerting:
                return self._worse(active, max_delay, at)
            if active < 2 and (max_delay or 0) < self.single_seconds:
                return None
            self.alerting = True
            self.event = "start"
            self.level = self._reached(max_delay)
            self.mild_since = None
            return f"東上線で遅延を検知しました（{active}本、最大約{max_delay // 60}分）"
        if not self.alerting:
            return None
        self.clear_since = self.clear_since or at
        if at - self.clear_since < HOLD:
            return None
        self.alerting = False
        self.event = "clear"
        self.clear_since = None
        return "東上線で遅延を検知中の列車がなくなりました"

    def _worse(self, active, max_delay, at):
        reached = self._reached(max_delay)
        if reached > self.level:
            self.level = reached
            self.mild_since = None
            self.event = "worse"
            return f"東上線の遅延が拡大しています（{active}本、最大約{max_delay // 60}分）"
        if max_delay >= self.single_seconds:
            self.mild_since = None
            return None
        # Slightly late trains can keep one alert open for hours. Once only those have
        # remained for HOLD, a later incident must be announced from the first step again.
        self.mild_since = self.mild_since or at
        if at - self.mild_since >= HOLD:
            self.level = 0
        return None

    @staticmethod
    def _reached(delay):
        return sum(delay >= level for level in LEVELS)

    def gap(self):
        """Call when a poll failed, was skipped or had no usable train.

        Nothing was observed, so neither quiet time is continuous any longer.
        """
        self.clear_since = None
        self.mild_since = None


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

    def send(self, message: str):
        try:
            self._queue.put_nowait(self._label + message)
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
        while (message := self._queue.get()) is not None:
            self.post(message)

    def close(self, timeout: float = 10):
        """Flush queued messages, waiting at most about ``timeout`` seconds."""
        try:
            self._queue.put(None, timeout=timeout)
        except Full:
            return
        self._thread.join(timeout)


class Notifier:
    def __init__(self, sender):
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
            if rule is self.primary and rule.event == "start":
                self.started = at
            print(
                f"alert_compare {self.started.isoformat()} {rule.single_seconds} "
                f"{rule.event} {at.isoformat()} {active} {max_delay or 0}",
                flush=True,
            )
            if rule is self.primary:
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
        return Notifier(Discord(url, label="" if live else "【デモ】"))
    except ValueError:
        print("notify disabled: invalid webhook URL", flush=True)
        return None
