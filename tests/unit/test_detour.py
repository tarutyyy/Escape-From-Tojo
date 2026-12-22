from pathlib import Path

import pytest

from tojo import detour

EXAMPLE = Path(__file__).parents[2] / "examples" / "detours.toml"


def plan(*detours, margin=10):
    return detour.Plan(
        margin_minutes=margin,
        trips=[
            detour.Trip(
                origin="甲",
                destination="乙",
                tojo_minutes=30,
                detours=[detour.Detour(name=name, minutes=value) for name, value in detours],
            )
        ],
    )


@pytest.mark.parametrize(
    ("resume", "expected"),
    [
        (29, "再開まで29分なら: 東上線を待つ（到着まで59分）"),
        (30, "再開まで30分なら: 東上線を待つ（到着まで60分）"),
        (31, "再開まで31分なら: 近道で迂回（1分早い）"),
    ],
)
def test_break_even_boundary(resume, expected):
    value = plan(("遠回り", 70), ("近道", 50))
    assert detour.report(value, value.trips[0], resume)[-1] == expected


def test_lists_fastest_detour_first():
    value = plan(("遠回り", 70), ("近道", 15), margin=5)
    assert detour.report(value, value.trips[0])[1:] == [
        "- 近道: 20分（余裕込み）。今すぐ再開しても迂回が早い",
        "- 遠回り: 75分（余裕込み）。再開まで45分より長くかかるなら迂回が早い",
    ]


def test_example_file_runs(capsys):
    detour.main([str(EXAMPLE), "--from", "朝霞台", "--resume", "45"])
    out = capsys.readouterr().out
    assert "朝霞台 → 池袋" in out
    assert "川越 →" not in out
    assert "15分早い" in out


@pytest.mark.parametrize(
    "arguments",
    [["missing.toml"], [str(EXAMPLE), "--from", "丙"], [str(EXAMPLE), "--resume", "-1"]],
)
def test_bad_arguments_exit(arguments):
    with pytest.raises(SystemExit):
        detour.main(arguments)
