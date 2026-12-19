from datetime import date, datetime, time

import pytest

from tojo.timetable.calendar import service_day

CUTOFF = time(3)


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [
        ("2030-03-30T00:02+09:00", "2030-03-29"),
        ("2030-03-29T17:59:59Z", "2030-03-29"),
        ("2030-03-30T03:00+09:00", "2030-03-30"),
    ],
)
def test_service_day(stamp, expected):
    assert service_day(datetime.fromisoformat(stamp), CUTOFF) == date.fromisoformat(expected)


def test_naive_timestamp():
    with pytest.raises(ValueError):
        service_day(datetime(2030, 3, 30), CUTOFF)
