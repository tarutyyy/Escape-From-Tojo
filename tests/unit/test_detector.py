from datetime import UTC, datetime, timedelta

import pytest

from tojo.collector.detector import BINS, Detector, Rule, bins
from tojo.collector.schemas import RAILWAY, Train

T0 = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)


def train(name, delay, offset):
    generated = T0 + timedelta(seconds=offset)
    return Train.model_validate(
        {
            "owl:sameAs": name,
            "odpt:railway": RAILWAY,
            "odpt:fromStation": "demo.A",
            "odpt:delay": delay,
            "dc:date": generated.isoformat(),
            "dct:valid": (generated + timedelta(minutes=5)).isoformat(),
        }
    )


def feed(detector, delay, offset, name="t1"):
    row = train(name, delay, offset)
    return detector.update([row], row.generated)


def test_confirms_after_two_new_generations():
    d = Detector()
    assert feed(d, 300, 0) == []
    [event] = feed(d, 320, 15)
    assert (event.kind, event.delay, event.latency) == ("delayed", 320, 15.0)
    assert d.delayed == 1
    assert feed(d, 330, 30) == []  # already active: no repeat


def test_repeated_generation_does_not_confirm():
    d = Detector()
    feed(d, 400, 0)
    assert feed(d, 400, 0) == []
    assert d.delayed == 0


def test_below_threshold_resets_streak():
    d = Detector()
    feed(d, 300, 0)
    feed(d, 299, 15)
    assert feed(d, 300, 30) == []
    assert [e.kind for e in feed(d, 300, 45)] == ["delayed"]


def test_hysteresis_clears_only_below_leave():
    d = Detector()
    feed(d, 300, 0)
    feed(d, 300, 15)
    assert feed(d, 200, 30) == []  # between leave and enter: stays active
    [event] = feed(d, 179, 45)
    assert event.kind == "cleared"
    assert d.delayed == 0


def test_gap_drops_pending_streak_but_keeps_active():
    d = Detector()
    feed(d, 500, 0)
    d.gap()
    assert feed(d, 500, 15) == []  # streak restarted
    assert [e.kind for e in feed(d, 500, 30)] == ["delayed"]
    d.gap()
    assert d.delayed == 1


def test_vanished_train_is_forgotten_and_trains_are_independent():
    d = Detector()
    rows = [train("a", 600, 0), train("b", 0, 0)]
    d.update(rows, T0)
    rows = [train("a", 600, 15), train("b", 0, 15)]
    [event] = d.update(rows, T0)
    assert event.train == "a"
    d.update([train("b", 0, 30)], T0)
    assert d.delayed == 0
    assert set(d.tracks) == {"b"}


def test_rule_validation():
    with pytest.raises(ValueError):
        Rule(enter=100, leave=200)
    with pytest.raises(ValueError):
        Rule(confirm=0)


def test_summary_counts_for_storage():
    d = Detector()
    assert d.summary(feed(d, 0, 0)) == (0, 0, 0, None, None)
    feed(d, 420, 15)
    events = feed(d, 450, 30)
    assert d.summary(events) == (1, 1, 0, 450, 15.0)
    assert d.summary(feed(d, 460, 45)) == (1, 0, 0, 460, None)
    assert d.summary(feed(d, 10, 60)) == (0, 0, 1, None, None)


def test_bins_are_cumulative_counts():
    rows = [train(str(i), delay, 0) for i, delay in enumerate((0, 59, 60, 300, 899, 900, 1200))]
    assert bins(rows) == [5, 4, 4, 4, 3, 3, 2]
    assert len(bins(rows)) == len(BINS)
    assert bins([]) == [0] * len(BINS)
