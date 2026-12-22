"""運転再開を待つ場合と迂回する場合を、手で書いた所要時間で比べる試作。"""

import argparse
import sys
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Detour(Model):
    name: str
    minutes: int = Field(gt=0)  # 徒歩、乗り換え、待ち時間を含む所要分


class Trip(Model):
    origin: str
    destination: str
    tojo_minutes: int = Field(gt=0)  # 再開後に東上線で着くまでの分
    detours: list[Detour] = Field(min_length=1)


class Plan(Model):
    margin_minutes: int = Field(default=10, ge=0)  # 迂回路の混雑や振替の余裕
    trips: list[Trip] = Field(min_length=1)


def break_even(plan: Plan, trip: Trip, detour: Detour) -> int:
    """再開までがこの分数を超えると、迂回のほうが早い。負なら今すぐ再開しても迂回が早い。"""
    return detour.minutes + plan.margin_minutes - trip.tojo_minutes


def report(plan: Plan, trip: Trip, resume: int | None = None) -> list[str]:
    lines = [f"{trip.origin} → {trip.destination}（再開後の東上線 {trip.tojo_minutes}分）"]
    detours = sorted(trip.detours, key=lambda detour: detour.minutes)
    for detour in detours:
        total = detour.minutes + plan.margin_minutes
        limit = break_even(plan, trip, detour)
        verdict = (
            "今すぐ再開しても迂回が早い"
            if limit < 0
            else f"再開まで{limit}分より長くかかるなら迂回が早い"
        )
        lines.append(f"- {detour.name}: {total}分（余裕込み）。{verdict}")
    if resume is None:
        return lines
    waiting = resume + trip.tojo_minutes
    best = detours[0]
    saved = waiting - (best.minutes + plan.margin_minutes)
    if saved > 0:
        lines.append(f"再開まで{resume}分なら: {best.name}で迂回（{saved}分早い）")
    else:
        lines.append(f"再開まで{resume}分なら: 東上線を待つ（到着まで{waiting}分）")
    return lines


def minutes(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("0 以上の分を指定してください")
    return value


def main(argv: list[str] | None = None) -> None:
    args_in = sys.argv[1:] if argv is None else argv
    if args_in[:1] == ["timetable"]:
        from .timetable import jr_detour

        return jr_detour.main(args_in[1:])
    parser = argparse.ArgumentParser(
        prog="python -m tojo.detour",
        description=__doc__,
        epilog="JR時刻表での計算は python -m tojo.detour timetable --help",
    )
    parser.add_argument("file", type=Path, help="所要時間を書いた TOML ファイル")
    parser.add_argument("--resume", type=minutes, help="運転再開までの見込み（分）")
    parser.add_argument("--from", dest="origin", help="この出発駅の経路だけ表示する")
    args = parser.parse_args(argv)
    try:
        plan = Plan.model_validate(tomllib.loads(args.file.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValidationError) as error:
        parser.error(f"{args.file} を読めません: {error}")
    trips = [trip for trip in plan.trips if args.origin in (None, trip.origin)]
    if not trips:
        parser.error(f"{args.origin} から出発する経路がありません")
    print("\n\n".join("\n".join(report(plan, trip, args.resume)) for trip in trips))


if __name__ == "__main__":
    main()
