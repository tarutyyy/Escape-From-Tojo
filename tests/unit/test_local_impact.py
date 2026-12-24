import json
from datetime import UTC, datetime, timedelta

import pytest

from tojo.collector import impact
from tojo.collector.schemas import RAILWAY, Train
from tojo.reporter.impact import demo, main, render

AT = datetime(2026, 12, 24, 1, tzinfo=UTC)


def train(direction="Inbound", start="Asaka", end="Wakoshi", delay=300):
    return Train.model_validate(
        {
            "owl:sameAs": "private-id",
            "odpt:railway": RAILWAY,
            "odpt:fromStation": "odpt.Station:Tobu.Tojo." + start,
            "odpt:toStation": "odpt.Station:Tobu.Tojo." + end if end else None,
            "odpt:railDirection": "odpt.RailDirection:" + direction if direction else None,
            "odpt:delay": delay,
            "dc:date": AT.isoformat(),
            "dct:valid": (AT + timedelta(seconds=40)).isoformat(),
        }
    )


def test_scope():
    data = demo(AT)
    out = render(data, AT, origin="朝霞台", destination="池袋")
    assert "観測3本　遅延2本（5分以上2本）　最大8分00秒" in out
    assert "朝霞→和光市" in out and "和光市→朝霞" not in out
    assert "下り" not in out and "川越付近" not in out
    reverse = render(data, AT, origin="池袋", destination="朝霞台")
    assert "和光市→朝霞" in reverse and "最大1分00秒" in reverse
    assert "観測なし" in render(data, AT, station="朝霞", direction=-1).splitlines()[1]
    assert "最大0分00秒" in render(data, AT, station="川越", direction=1)
    assert "観測2本" in render(data, AT, station="朝霞台", direction=-1)
    assert "朝霞→和光市" not in render(data, AT, origin="朝霞台", destination="朝霞")


def test_reject_bad_direction_station_and_time():
    bad = [
        train(None),
        train("Outbound"),
        train(start="Unknown"),
        train(end="Unknown"),
        train().model_copy(update={"generated": AT + timedelta(minutes=1)}),
        train().model_copy(update={"valid": AT}),
    ]
    data = impact.snapshot([train(), *bad], AT, 1)
    assert data["excluded"] == len(bad) + 1
    assert len(data["groups"]) == 1
    assert "5分以上1本" in render(data, AT)
    assert "private-id" not in json.dumps(data)
    with pytest.raises(ValueError):
        render(data, AT + timedelta(seconds=40))
    with pytest.raises(ValueError):
        render(demo(AT), AT + timedelta(seconds=60))


def test_replace_and_expire(tmp_path, monkeypatch):
    path = tmp_path / "impact.json"
    monkeypatch.setattr(impact, "PATH", path)
    impact.publish_snapshot(impact.snapshot([train()], AT))
    assert path.stat().st_mode & 0o077 == 0
    assert "最大5分00秒" in render(json.loads(path.read_text()), AT)
    impact.publish_snapshot({})
    with pytest.raises(ValueError):
        render(json.loads(path.read_text()), AT)
    impact.publish_snapshot(impact.snapshot([], AT))
    with pytest.raises(ValueError):
        render(json.loads(path.read_text()), AT)
    monkeypatch.setattr(impact, "PATH", tmp_path / "missing" / "data")
    impact.publish_snapshot(impact.snapshot([train()], AT))


@pytest.mark.parametrize(
    "args",
    [
        ["--from", "池袋"],
        ["--station", "不明"],
        ["--from", "川越", "--to", "川越"],
        ["--direction", "下り", "--from", "川越", "--to", "池袋"],
    ],
)
def test_invalid_selection(args):
    with pytest.raises(SystemExit) as exc:
        main(["--demo", *args])
    assert exc.value.code


def test_passage_counts_only_first_station_observation_per_direction():
    counter = impact.PassageCounter()

    def tick(*rows):
        data = impact.snapshot(rows, AT, counter=counter)
        assert "private-id" not in json.dumps(data)
        return data["passages"]

    assert tick(train(start="Asakadai", end=None)) == []
    assert tick(train(end=None)) == [[-1, 11, 300, 1]]
    assert tick() == []
    assert tick(train(delay=420)) == []
    assert tick(train("Outbound", end=None)) == [[1, 11, 300, 1]]
    assert tick(train(None)) == []
    assert tick(*[train().model_copy(update={"identifier": str(i)}) for i in range(2)]) == [
        [-1, 11, 300, 2]
    ]
