"""In-memory shadow comparison. Never fetch Train or write to the collector DB."""

from collections import Counter, deque
from datetime import UTC, datetime
from threading import Condition, Event, Thread

from tojo.timetable.calendar import JST
from tojo.timetable.comparison import compare
from tojo.timetable.matching import Network

from .static_plan import DIRECTIONS


class Shadow:
    def __init__(self, capacity=2, clock=lambda: datetime.now(UTC)):
        if capacity < 1:
            raise ValueError("positive queue capacity required")
        self.clock = clock
        self.pending = deque(maxlen=capacity)
        self.condition = Condition()
        self.network = None
        self.closed = False
        self.blocked = Event()
        self.counts = Counter()
        self.groups = Counter()
        self.generation = 0
        self.worker = Thread(target=self._run, daemon=True)
        self.worker.start()

    def replace(self, network: Network | None):
        """Publish a fully built plan. Invalidate queued and in-flight work."""
        with self.condition:
            if self.closed:
                return
            self.generation += 1
            self.counts["discarded"] += len(self.pending)
            self.pending.clear()
            self.network = network
            self.condition.notify_all()

    def submit(self, received, rows):
        with self.condition:
            if self.closed:
                return
            if self.network is None:
                self.counts["no_plan"] += 1
                return
            if len(self.pending) == self.pending.maxlen:
                self.counts["dropped"] += 1
            self.pending.append((received, tuple(rows)))
            self.condition.notify()

    def close(self):
        with self.condition:
            self.closed = True
            self.generation += 1
            self.network = None
            self.pending.clear()
            self.condition.notify_all()
        self.worker.join(timeout=1)

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or self.pending)
                if self.closed:
                    return
                received, rows = self.pending.popleft()
                network, generation = self.network, self.generation
            try:
                counts, groups = self._measure(network, received, rows)
            except Exception:  # noqa: BLE001 - isolate comparison failures without logging payloads
                counts, groups = Counter(errors=1), Counter()
            finally:
                del rows, network
            with self.condition:
                if generation == self.generation:
                    self.counts.update(counts)
                    self.groups.update(groups)
                else:
                    self.counts["discarded"] += 1
                self.condition.notify_all()

    def _measure(self, network, received, rows):
        rows = tuple(
            row.model_copy(update={"direction": DIRECTIONS[row.direction]})
            if row.direction in DIRECTIONS
            else row
            for row in rows
        )
        snapshot = compare(network, rows, received, self.clock())
        counts = Counter(
            samples=1,
            valid=len(rows),
            unseen=len(snapshot.unseen),
            unavailable=len(rows) - len(snapshot.rows),
            gaps=int(bool(snapshot.reason)),
        )
        groups = Counter()
        for train in rows:
            direction = train.direction if train.direction in ("in", "out") else "unknown"
            groups[direction, train.generated.astimezone(JST).hour, "valid", "有効観測"] += 1
        for result in snapshot.rows:
            match = result.match
            row = match.train
            hour = row.generated.astimezone(JST).hour
            direction = row.direction if row.direction in ("in", "out") else "unknown"
            groups[direction, hour, match.status, match.reason] += 1
            counts[match.status] += 1
            if (received - row.generated).total_seconds() > 60:
                counts["older_than_60s"] += 1
        return counts, groups
