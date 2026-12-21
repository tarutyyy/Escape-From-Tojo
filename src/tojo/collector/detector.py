"""Per-train delay detection over successive Train observations.

A train becomes *delayed* once its reported delay stays at or above ``enter`` seconds
for ``confirm`` observations with distinct generation times. It is *cleared* once the
delay drops below ``leave``. Using two thresholds avoids flapping around one value, and
requiring new generation times keeps a cached response from confirming itself.
"""

from dataclasses import dataclass, field
from datetime import datetime

from .schemas import Train

BINS = (60, 120, 180, 300, 420, 600, 900)  # seconds; matches db/migrations/0007


def bins(rows: list[Train]) -> list[int]:
    """Trains delayed by at least each threshold, for re-evaluating thresholds offline."""
    return [sum(row.delay >= limit for row in rows) for limit in BINS]


@dataclass(frozen=True)
class Rule:
    enter: int = 300  # seconds of delay that start a streak
    leave: int = 180  # active trains clear only below this
    confirm: int = 2  # observations with distinct generation times required

    def __post_init__(self):
        if not 0 < self.leave <= self.enter or self.confirm < 1:
            raise ValueError("require 0 < leave <= enter and confirm >= 1")


@dataclass(frozen=True)
class Event:
    kind: str  # "delayed" or "cleared"
    train: str
    delay: int
    generated: datetime  # generation time of the observation that triggered the event
    received: datetime
    latency: float | None  # seconds from first crossing to detection; None for "cleared"


@dataclass
class _Track:
    active: bool = False
    streak: int = 0
    first: datetime | None = None  # generation time of the first crossing
    last: datetime | None = None
    delay: int = 0


@dataclass
class Detector:
    rule: Rule = field(default_factory=Rule)
    tracks: dict[str, _Track] = field(default_factory=dict)

    def update(self, rows: list[Train], received: datetime) -> list[Event]:
        """Feed one successful Train observation. Trains that vanished are forgotten."""
        events = []
        seen = set()
        for row in rows:
            seen.add(row.identifier)
            track = self.tracks.setdefault(row.identifier, _Track())
            if track.last is not None and row.generated <= track.last:
                continue  # same or older data: neither confirms nor clears
            track.last = row.generated
            track.delay = row.delay
            event = self._step(track, row, received)
            if event:
                events.append(event)
        for key in self.tracks.keys() - seen:
            del self.tracks[key]
        return events

    def _step(self, track, row, received):
        rule = self.rule
        if track.active:
            if row.delay < rule.leave:
                track.active = False
                track.streak = 0
                track.first = None
                return Event("cleared", row.identifier, row.delay, row.generated, received, None)
            return None
        if row.delay < rule.enter:
            track.streak = 0
            track.first = None
            return None
        track.streak += 1
        track.first = track.first or row.generated
        if track.streak < rule.confirm:
            return None
        track.active = True
        latency = (row.generated - track.first).total_seconds()
        return Event("delayed", row.identifier, row.delay, row.generated, received, latency)

    def gap(self):
        """Call after a failed or skipped poll: pending streaks are no longer consecutive."""
        for track in self.tracks.values():
            if not track.active:
                track.streak = 0
                track.first = None
                track.last = None

    @property
    def delayed(self) -> int:
        return sum(track.active for track in self.tracks.values())

    def summary(self, events: list[Event]):
        """Counts for storage: (active, started, cleared, max active delay, max latency)."""
        new = [e for e in events if e.kind == "delayed"]
        delays = [t.delay for t in self.tracks.values() if t.active]
        return (
            len(delays),
            len(new),
            len(events) - len(new),
            max(delays, default=None),
            max((e.latency for e in new), default=None),
        )
