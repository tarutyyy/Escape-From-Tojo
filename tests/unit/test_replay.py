import io
import json
from datetime import UTC, datetime, timedelta

import pytest

from tojo.collector.detector import BINS
from tojo.reporter import replay
from tojo.reporter.replay import Poll, Span, announcements, detect, load, main

T0 = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
GAP = timedelta(seconds=40)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def bins_for(delay):
    return tuple(int(delay >= limit) for limit in BINS)


def poll(seconds, delay, *, generated=None):
    # Generation time advances every 30 s while polls arrive every 15 s.
    stamp = at(seconds // 30 * 30 - 20) if generated is None else generated
    return Poll(at(seconds), stamp, bins_for(delay))


def ramp(seconds):
    """One train: late from t=600 s, +1 s per second, back to time at t=2400 s."""
    return 0 if seconds < 600 or seconds >= 2400 else min(900, 100 + seconds - 600)


def line(skip=()):
    return [poll(s, ramp(s)) for s in range(0, 3000, 15) if not any(a <= s < b for a, b in skip)]


def test_confirm_needs_a_new_generation_each_time():
    one = detect(line(), 300, 300, 1, GAP)
    two = detect(line(), 300, 300, 2, GAP)
    assert len(one) == len(two) == 1
    assert one[0].start == at(810)  # first poll at or after 800 s with data seen once
    assert two[0].start - one[0].start == timedelta(seconds=30)


def test_repeated_generation_never_confirms():
    stale = [poll(s, 500, generated=at(0)) for s in range(0, 600, 15)]
    assert detect(stale, 300, 300, 2, GAP) == []
    assert len(detect(stale, 300, 300, 1, GAP)) == 1


def test_gap_breaks_pending_streak():
    full = detect(line(), 300, 300, 2, GAP)[0].start
    broken = detect(line(skip=[(795, 900)]), 300, 300, 2, GAP)[0].start
    assert broken > full


def test_hysteresis_keeps_the_span_open_longer():
    sharp = detect(line(), 300, 300, 1, GAP)[0]
    held = detect(line(), 300, 180, 1, GAP)[0]
    assert held.end >= sharp.end


def test_unstored_bins_cannot_detect():
    rows = [Poll(at(s), at(s), None) for s in range(0, 300, 15)]
    assert detect(rows, 180, 180, 1, GAP) == []


def test_announcement_episodes_merge_and_ignore_unknown():
    notices = [
        (at(0), False),
        (at(100), True),
        (at(400), None),
        (at(500), True),
        (at(2000), True),
    ]
    assert announcements(notices, timedelta(minutes=10)) == [
        Span(at(100), at(500)),
        Span(at(2000), at(2000)),
    ]
    assert announcements(notices, timedelta(minutes=30)) == [Span(at(100), at(2000))]
    assert announcements(notices, timedelta(minutes=1)) == [
        Span(at(100), at(100)),
        Span(at(500), at(500)),
        Span(at(2000), at(2000)),
    ]


def evaluate(polls, notices, **kw):
    return replay.evaluate(
        polls,
        notices,
        enters=kw.get("enters", [300]),
        confirms=kw.get("confirms", [1, 2]),
        lead=timedelta(minutes=30),
        merge_gap=timedelta(minutes=10),
        max_gap=GAP,
    )


def test_lead_miss_and_false_detection():
    polls = line() + [poll(s, 400) for s in range(5000, 5100, 15)]
    notices = [(at(1500), True), (at(1700), True)]
    episodes, hours, results = evaluate(polls, notices)
    assert len(episodes) == 1
    assert hours == pytest.approx((3000 - 15 + 100 - 15) / 3600, rel=0.2)
    sharp = next(r for r in results if (r.enter, r.leave, r.confirm) == (300, 300, 1))
    assert (sharp.matched, sharp.missed, sharp.false, sharp.flaps) == (1, 0, 1, 0)
    assert sharp.leads == (690.0,)
    two = next(r for r in results if (r.enter, r.leave, r.confirm) == (300, 300, 2))
    assert two.leads[0] == 660.0  # a later detection leaves less lead time


def test_miss_when_nothing_is_detected():
    polls = [poll(s, 0) for s in range(0, 600, 15)]
    _, _, results = evaluate(polls, [(at(300), True)])
    assert all(r.missed == 1 and r.matched == 0 for r in results)


def test_main_prints_table_and_marks_current_rule():
    rows = [
        {
            "api": "Train",
            "time": p.time.isoformat(),
            "generated": p.generated.isoformat(),
            "bins": list(p.bins),
        }
        for p in line()
    ] + [{"api": "TrainInformation", "time": at(1500).isoformat(), "label": "遅延の案内"}]
    out = io.StringIO()
    stream = io.StringIO("\n".join(json.dumps(r) for r in rows))
    import contextlib

    with contextlib.redirect_stdout(out):
        assert main(["--enter", "180,300", "--confirm", "1,2"], stream) == 0
    text = out.getvalue()
    assert "<- 現行" in text
    assert "公式の遅延案内 1件" in text
    assert "注意" in text  # fewer than 5 episodes


def test_load_rejects_wrong_bin_count_and_blank_lines():
    bad = json.dumps({"api": "Train", "time": at(0).isoformat(), "bins": [1, 2]})
    with pytest.raises(ValueError):
        load(io.StringIO(bad))
    ok = json.dumps({"api": "Train", "time": at(0).isoformat(), "generated": None, "bins": None})
    polls, notices = load(io.StringIO("\n" + ok + "\n"))
    assert len(polls) == 1 and polls[0].bins is None and notices == []


def test_no_polls_is_reported():
    assert main([], io.StringIO("")) == 1
