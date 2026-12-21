"""One explicitly selected operating day. No dynamic API requests or disk cache."""

import hashlib
import json
from datetime import date, time

import httpx

from tojo.timetable.calendar import PlanDay, ScheduleUnavailable
from tojo.timetable.matching import Network
from tojo.timetable.plan import Pattern, build_schedule

from .schemas import RAILWAY

CALENDARS = {"weekday": "odpt.Calendar:Weekday", "weekend": "odpt.Calendar:SaturdayHoliday"}
DIRECTIONS = {"odpt.RailDirection:Outbound": "out", "odpt.RailDirection:Inbound": "in"}


class RequestBlocked(ScheduleUnavailable):
    """A provider stop signal applies to both static and dynamic requests."""


def download(client: httpx.Client, key: str, calendar: str, allowed):
    def get(kind, params):
        if not allowed():
            raise ScheduleUnavailable("static request disabled")
        response = client.get(
            "https://api-challenge.odpt.org/api/v4/odpt:" + kind,
            params={**params, "acl:consumerKey": key},
        )
        if (
            response.status_code in (401, 403, 429)
            or response.headers.get("retry-after", "0") != "0"
            or any(
                name.startswith("x-ratelimit-remaining") and value == "0"
                for name, value in response.headers.items()
            )
        ):
            raise RequestBlocked("static request blocked")
        if response.status_code != 200:
            raise ScheduleUnavailable("static request failed")
        rows = response.json()
        if not isinstance(rows, list) or not 0 < len(rows) < 1000:
            raise ScheduleUnavailable("empty or potentially truncated response")
        return rows

    calendar_id = CALENDARS[calendar]
    (railway,) = get("Railway", {"owl:sameAs": RAILWAY})
    rows = get("TrainTimetable", {"odpt:railway": RAILWAY, "odpt:calendar": calendar_id})
    return railway, rows


def prepare(railway, rows, day: date, calendar: str, cutoff: time) -> Network:
    if railway["owl:sameAs"] != RAILWAY:
        raise ScheduleUnavailable("wrong railway")
    order = sorted(railway["odpt:stationOrder"], key=lambda entry: entry["odpt:index"])
    if len({s["odpt:index"] for s in order}) != len(order):
        raise ScheduleUnavailable("duplicate station index")
    stations = tuple(s["odpt:station"] for s in order)
    operator = railway["odpt:operator"]
    directions = {
        railway["odpt:ascendingRailDirection"]: "out",
        railway["odpt:descendingRailDirection"]: "in",
    }
    if directions != DIRECTIONS:
        raise ScheduleUnavailable("unexpected direction mapping")
    services = {}
    termini = {}
    for row in rows:
        key = row["owl:sameAs"]
        if (
            key in services
            or row["odpt:railway"] != RAILWAY
            or row["odpt:operator"] != operator
            or row["odpt:calendar"] != CALENDARS[calendar]
        ):
            raise ScheduleUnavailable("inconsistent timetable")
        events = row["odpt:trainTimetableObject"]
        stops = []
        for index, event in enumerate(events):
            arrival = event.get("odpt:arrivalStation")
            departure = event.get("odpt:departureStation")
            if arrival and departure and arrival != departure:
                raise ScheduleUnavailable("station mismatch")
            arrives = event.get("odpt:arrivalTime")
            departs = event.get("odpt:departureTime")
            # ODPT usually lists intermediate stops with a departure only: treat it as no dwell.
            if index and arrives is None:
                arrives = departs
            if index < len(events) - 1 and departs is None:
                departs = arrives
            stops.append((arrival or departure, arrives, departs))
        (terminus,) = row["odpt:destinationStation"]
        termini[key] = terminus
        services[key] = (row["odpt:trainNumber"], directions[row["odpt:railDirection"]], stops)
    version = hashlib.sha256(
        json.dumps([stations, operator, services, termini], sort_keys=True).encode()
    ).hexdigest()
    plan = PlanDay(day, version, calendar, cutoff)
    patterns = {k: Pattern(version, calendar, *v) for k, v in services.items()}
    return Network(build_schedule(plan, stations, patterns), RAILWAY, operator, stations, termini)
