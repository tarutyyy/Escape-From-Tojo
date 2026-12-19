"""Scheduled positions for one railway, independent of live observations.

Call calendar.select_day with an aware timestamp, a local operating-day
cutoff, inclusive version ranges and date overrides. Supply holidays and
special schedules explicitly. An override of None blocks an unresolved day.
Unlisted dates use a simple Monday-Friday / weekend calendar.

Pass that PlanDay, outbound station order and service ID -> plan.Pattern
to plan.build_schedule. Use DaySchedule.positions(at) for the selected day.
A pair (A, D) spans the entire interval between timed stops, including any
untimed stations. (B, B) denotes station B. During each event minute both
the station and adjacent interval may be possible. An empty mapping means
no planned trains at that instant. Catch calendar.ScheduleUnavailable
separately for missing plans. Never reuse a stale plan on failure.
"""
