"""Conservative one-to-one matching within a single observed snapshot."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from tojo.collector.schemas import Train

from .calendar import service_day
from .plan import DaySchedule, Service


@dataclass(frozen=True)
class Network:
    schedule: DaySchedule
    railway: str
    operator: str
    stations: tuple[str, ...]
    termini: Mapping[str, str]


@dataclass(frozen=True)
class Match:
    train: Train
    status: str
    reason: str
    candidates: tuple[Service, ...]

    @property
    def service(self) -> Service | None:
        return self.candidates[0] if self.status == "unique" else None


def candidates(network: Network, row: Train) -> tuple[Service, ...]:
    day = network.schedule.plan
    if row.invalid_metadata:
        return ()
    if service_day(row.generated, day.cutoff) != day.day or row.railway != network.railway:
        return ()
    if row.operator is not None and row.operator != network.operator:
        return ()
    if not row.timetable and not (row.operator and row.number and row.direction):
        return ()
    found = []
    for service in network.schedule.services:
        if row.timetable and row.timetable != service.identifier:
            continue
        if row.number and row.number != service.number:
            continue
        if row.direction and row.direction != service.direction:
            continue
        terminus = network.termini.get(service.identifier, service.stops[-1].station)
        if row.terminus and row.terminus != terminus:
            continue
        if row.generated < service.stops[0].departure:
            continue
        found.append(service)
    return tuple(found)


def match(network: Network, rows: Sequence[Train]) -> list[Match]:
    groups = [candidates(network, row) for row in rows]
    claims = Counter(service.identifier for group in groups for service in group)
    result = []
    for row, group in zip(rows, groups, strict=True):
        if not group:
            status, reason = "unmatched", "条件不足または不一致"
        elif len(group) > 1:
            status, reason = "ambiguous", "複数候補"
        elif claims[group[0].identifier] > 1:
            status, reason = "ambiguous", "割当競合"
        else:
            status, reason = "unique", "時刻表参照" if row.timetable else "複合条件"
        result.append(Match(row, status, reason, group))
    return result
