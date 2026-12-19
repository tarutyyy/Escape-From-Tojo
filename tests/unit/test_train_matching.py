from datetime import datetime, timedelta

import pytest

from tojo.collector.observer import observe
from tojo.collector.schemas import RAILWAY, TRAIN

NOW = datetime.fromisoformat("2030-03-29T08:02:00+09:00")
ROW = {
    "odpt:railway": RAILWAY,
    "dc:date": NOW.isoformat(),
    "dct:valid": (NOW + timedelta(minutes=5)).isoformat(),
    "owl:sameAs": "one",
    "odpt:fromStation": "A",
    "odpt:toStation": "B",
    "odpt:delay": 0,
}
META = {
    "odpt:trainNumber": "01",
    "odpt:operator": "Synthetic",
    "odpt:railDirection": "out",
    "odpt:destinationStation": ["C"],
    "odpt:trainTimetable": ["local"],
}


@pytest.mark.parametrize("value", [None, {}, False, 12, ["a", "b"], " "])
def test_aggregate_unchanged(value):
    old = observe(TRAIN, [ROW], NOW)
    for meta in [META, dict.fromkeys(META, value)]:
        new = observe(TRAIN, [ROW | meta], NOW)
        assert new.fingerprint() == old.fingerprint()
        assert new.summary(None) == old.summary(None)
        assert new.exclusions == old.exclusions
        assert new.rows[0].destination == "B"
        assert new.rows[0].terminus == ("C" if meta == META else None)
