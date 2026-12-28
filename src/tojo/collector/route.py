"""Judge whether みずほ台 → 池袋 (inbound) needs another choice, section by section.

Each section has its own action, so each is judged by the time lost *inside* it. Trains that
arrive late but then run normally do not make the section worth avoiding. When a train
that entered is overdue at the exit, the overdue time counts too, because a stopped train's
reported delay may lag. The loss approximates a passenger's; it is not a measured arrival time.
"""

import statistics
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

MINUTE = timedelta(minutes=1)
RECENT = 10 * MINUTE  # passages at each end whose median delays are compared
KEEP = 40 * MINUTE
# Trains leaving now entered about one transit time ago. Delays there may have changed quickly
# and real transit times vary, so the highest median over these shifts is the reference.
SHIFTS = (-5, 0, 5, 10)
FEWEST = 2
GRACE = 5.0  # minutes a train may be overdue at the exit without counting as lost
ENTER = 3 * MINUTE
LEAVE = 5 * MINUTE
DARK = 10 * MINUTE  # a section without a judged loss for this long cannot be seen
SUSPENDED = "運転見合わせの案内"
BREAK = 5 * MINUTE  # longer without data: earlier passages no longer count
SESSION = 60 * MINUTE  # longer without data: another day, so open episodes are dropped too
INBOUND = -1


@dataclass(frozen=True)
class Section:
    name: str
    entry: tuple[int, ...]  # station numbers at or just past the entrance
    exit: tuple[int, ...]
    transit: float  # usual minutes from entry to exit, approximate
    limit: float  # minutes lost before the action is worthwhile
    action: str
    advice: str


# 池袋 0, 和光市 10, 朝霞台 12, みずほ台 15. Express trains may skip a number, so use neighbours.
SECTIONS = (
    Section(
        "みずほ台→朝霞台",
        (15, 14),
        (12, 11),
        8,
        20,
        "出発を見合わせる",
        "急ぎでなければ出発を遅らせてください",
    ),
    Section(
        "朝霞台→和光市",
        (12, 11),
        (10, 9),
        5,
        30,
        "朝霞台で武蔵野線へ",
        "朝霞台で武蔵野線への乗り換えを検討してください",
    ),
    Section(
        "和光市→池袋",
        (10, 9),
        (2, 1, 0),
        15,
        10,
        "和光市で有楽町線・副都心線へ",
        "和光市で有楽町線・副都心線への乗り換えを検討してください",
    ),
)


@dataclass
class Episode:
    start: datetime
    loss: float
    peak: float
    end: datetime
    cleared: bool = False


@dataclass
class Watch:
    """Track one section. Each return above the limit after clearing is a new episode."""

    section: Section
    passed: dict[str, deque] = field(default_factory=lambda: {"entry": deque(), "exit": deque()})
    waiting: datetime | None = None  # when the oldest train still expected at the exit entered
    since: datetime | None = None  # start of the current run toward a state change
    judged: datetime | None = None  # last time the loss was known
    measured: bool = False  # delays at both ends were compared in the last judgement
    record: bool = False  # keep every value for analysis; the live process must not
    episode: Episode | None = None
    episodes: list[Episode] = field(default_factory=list)
    losses: list[tuple[datetime, float]] = field(default_factory=list)
    unknown: list[datetime] = field(default_factory=list)
    ends: list[tuple] = field(default_factory=list)  # (time, entry, exit) delays in minutes

    def interrupted(self, gap):
        self.passed = {"entry": deque(), "exit": deque()}
        self.waiting = None
        self.since = None
        if gap > SESSION:
            self.episode = None

    def loss(self, at, groups):
        """Minutes lost in the section, or None when it cannot be judged."""
        s = self.section
        inside = sum(g[3] for g in groups if s.exit[0] < g[1] <= s.entry[0])
        if groups and not inside:
            self.waiting = None  # other trains are visible, so this section really is empty
        if not inside or not self.passed["exit"]:
            return None
        overdue = 0.0
        if self.waiting:
            overdue = (at - self.waiting) / MINUTE - s.transit - GRACE
        after = self.delay("exit", at)
        before = [self.delay("entry", at - (s.transit + x) * MINUTE) for x in SHIFTS]
        before = max((x for x in before if x is not None), default=None)
        added = 0.0
        self.measured = after is not None and before is not None
        if self.measured:
            added = after - before
            if self.record:
                self.ends.append((at, before, after))
        elif not self.waiting:
            return None  # nothing measured is not the same as nothing lost
        return max(0.0, overdue, added)

    def delay(self, key, until):
        """Median delay in minutes of passages in the RECENT window ending at ``until``."""
        values = [delay for t, delay in self.passed[key] if until - RECENT < t <= until]
        return statistics.median(values) / 60 if len(values) >= FEWEST else None

    def update(self, at, passages, groups):
        """Return a message when an episode starts or ends."""
        for key, stations in (("entry", self.section.entry), ("exit", self.section.exit)):
            queue = self.passed[key]
            for _, station, delay, count in passages:
                if station in stations:
                    queue.extend([(at, delay)] * count)
            while len(queue) > 1 and at - queue[0][0] > KEEP:
                queue.popleft()
        entered = [t for t, _ in self.passed["entry"]]
        if self.passed["exit"] and self.passed["exit"][-1][0] == at:
            # Trains are not followed individually: assume those due by now have left.
            due = at - self.section.transit * MINUTE
            self.waiting = next((t for t in entered if t > due), None)
        elif self.waiting is None and entered and entered[-1] == at:
            self.waiting = at
        loss = self.loss(at, groups)
        if loss is None:
            if self.record:
                self.unknown.append(at)
            self.since = None  # unknown neither starts nor ends an episode
            return None
        self.judged = at
        if self.record:
            self.losses.append((at, loss))
        current = self.episode
        if current:
            current.end = at
            current.peak = max(current.peak, loss)
        if current:
            # Without delays at both ends, "nothing overdue" does not prove a recovery.
            turning = self.measured and loss < self.section.limit / 2
        else:
            turning = loss >= self.section.limit
        if not turning:
            self.since = None
            return None
        self.since = self.since or at
        if at - self.since < (LEAVE if current else ENTER):
            return None
        self.since = None
        if current:
            current.cleared = True
            self.episode = None
            if loss < 1:
                return f"{self.section.name}はほぼ普段どおりに戻りました"
            return f"{self.section.name}の余分な時間が約{loss:.0f}分まで減りました"
        self.episode = Episode(at, loss, loss, at)
        if self.record:
            self.episodes.append(self.episode)
        return f"{self.section.name}で約{loss:.0f}分余計にかかっています。{self.section.advice}"


@dataclass
class Stop:
    """An announced suspension during which some section could not be seen."""

    start: datetime
    end: datetime
    sections: list[str]


class Route:
    """Turn train snapshots and notice categories into messages about one trip.

    Used unchanged by the live notifier and by the offline replay.
    """

    def __init__(self, sections=SECTIONS, record=False):
        self.watches = [Watch(s, record=record) for s in sections]
        self.record = record
        self.stops: list[Stop] = []
        self.stop: Stop | None = None
        self._train = self._info = self._begin = self._since = None

    def trains(self, at, passages, groups) -> list[str]:
        """Feed one successful snapshot in the ``impact_v1`` row format."""
        first = max(w.section.entry[0] for w in self.watches)
        passages = [p for p in passages if p[0] == INBOUND and p[1] <= first]
        groups = [g for g in groups if g[0] == INBOUND and g[1] <= first]
        gap = at - self._train if self._train else timedelta()
        self._train = at
        if gap > BREAK:
            for watch in self.watches:
                watch.interrupted(gap)
        return [m for w in self.watches if (m := w.update(at, passages, groups))]

    def notice(self, at, label) -> list[str]:
        """Feed one notice category. None means no usable notice, which changes nothing."""
        if label is None:
            return []
        gap = at - self._info if self._info else timedelta()
        self._info = at
        if gap > BREAK:
            self._since = self._begin = None
        if gap > SESSION:
            self.stop = None
        self._begin = self._begin or at
        dark = [
            w.section.name
            for w in self.watches
            if at - max(self._begin, w.judged or self._begin) >= DARK
        ]
        # Trains may reappear for a while; the same suspension must not be announced twice.
        state = SUSPENDED in label and bool(dark or self.stop)
        if self.stop:
            self.stop.end = at
        if state == bool(self.stop):
            self._since = None
            return []
        self._since = self._since or at
        if at - self._since < (LEAVE if self.stop else ENTER):
            return []
        self._since = None
        if self.stop:
            self.stop = None
            return ["公式の運転見合わせの発表がなくなりました。遅れは残っている場合があります"]
        self.stop = Stop(at, at, dark)
        if self.record:
            self.stops.append(self.stop)
        names = "、".join(dark)
        return [
            f"公式が運転見合わせを発表中で、{names}の列車を確認できません。乗る前に運行情報を確認してください"
        ]
