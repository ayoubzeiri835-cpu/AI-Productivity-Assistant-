from datetime import date, datetime, time, timedelta, timezone

import pytest

from app.schemas.scheduling import BusySlot, SchedulableTask, SchedulingContext
from app.services.scheduling_engine import (
    EarliestDeadlineFirstStrategy,
    SchedulingEngine,
    WeightedPriorityStrategy,
)

DAY1 = date(2026, 6, 15)  # Monday
DAY2 = date(2026, 6, 16)
DAY3 = date(2026, 6, 17)


def ctx(start=DAY1, end=DAY1, work_start=time(9, 0), work_end=time(17, 0)) -> SchedulingContext:
    return SchedulingContext(start_date=start, end_date=end, working_hours_start=work_start, working_hours_end=work_end)


def dt(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)


def task(task_id, score=50.0, duration_minutes=60, deadline=None, dependencies=None):
    return SchedulableTask(
        task_id=task_id,
        score=score,
        duration_minutes=duration_minutes,
        deadline=deadline,
        dependencies=dependencies or [],
    )


# --- Basic scheduling ----------------------------------------------------

def test_single_task_is_scheduled():
    engine = SchedulingEngine()
    result = engine.schedule([task(1, duration_minutes=60)], ctx())
    assert result.unscheduled_task_ids == []
    assert len(result.scheduled) == 1
    c = result.scheduled[0]
    assert c.task_id == 1
    assert c.start_datetime == dt(DAY1, 9)
    assert c.end_datetime == dt(DAY1, 10)


def test_multiple_tasks_with_different_durations_do_not_overlap():
    engine = SchedulingEngine()
    tasks = [task(1, score=90, duration_minutes=60), task(2, score=80, duration_minutes=30), task(3, score=60, duration_minutes=90)]
    result = engine.schedule(tasks, ctx(work_start=time(9, 0), work_end=time(12, 0)))
    assert result.unscheduled_task_ids == []
    by_id = {c.task_id: c for c in result.scheduled}
    assert by_id[1].start_datetime == dt(DAY1, 9) and by_id[1].end_datetime == dt(DAY1, 10)
    assert by_id[2].start_datetime == dt(DAY1, 10) and by_id[2].end_datetime == dt(DAY1, 10, 30)
    assert by_id[3].start_datetime == dt(DAY1, 10, 30) and by_id[3].end_datetime == dt(DAY1, 12)


# --- Working hours ----------------------------------------------------

def test_task_fits_exactly_inside_working_hours():
    engine = SchedulingEngine()
    result = engine.schedule([task(1, duration_minutes=480)], ctx(work_start=time(9, 0), work_end=time(17, 0)))
    assert result.scheduled[0].start_datetime == dt(DAY1, 9)
    assert result.scheduled[0].end_datetime == dt(DAY1, 17)


def test_task_cannot_fit_in_a_single_day_is_unscheduled():
    engine = SchedulingEngine()
    result = engine.schedule([task(1, duration_minutes=481)], ctx(work_start=time(9, 0), work_end=time(17, 0)))
    assert result.scheduled == []
    assert result.unscheduled_task_ids == [1]


def test_task_spans_multiple_available_days_when_no_slot_today():
    engine = SchedulingEngine()
    busy_all_day = [BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 17))]
    result = engine.schedule([task(1, duration_minutes=60)], ctx(start=DAY1, end=DAY2), busy_slots=busy_all_day)
    assert result.unscheduled_task_ids == []
    assert result.scheduled[0].start_datetime == dt(DAY2, 9)


def test_task_cannot_be_scheduled_outside_working_hours_bounds():
    engine = SchedulingEngine()
    busy = [BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 16, 45))]
    result = engine.schedule([task(1, duration_minutes=60)], ctx(end=DAY1), busy_slots=busy)
    assert result.unscheduled_task_ids == [1]


# --- Busy periods ----------------------------------------------------

def test_busy_period_before_task():
    engine = SchedulingEngine()
    busy = [BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 10))]
    result = engine.schedule([task(1, duration_minutes=60)], ctx(), busy_slots=busy)
    assert result.scheduled[0].start_datetime == dt(DAY1, 10)


def test_busy_period_after_task_does_not_affect_earliest_slot():
    engine = SchedulingEngine()
    busy = [BusySlot(start_datetime=dt(DAY1, 14), end_datetime=dt(DAY1, 15))]
    result = engine.schedule([task(1, duration_minutes=60)], ctx(), busy_slots=busy)
    assert result.scheduled[0].start_datetime == dt(DAY1, 9)


def test_busy_period_splitting_available_time():
    engine = SchedulingEngine()
    busy = [BusySlot(start_datetime=dt(DAY1, 10), end_datetime=dt(DAY1, 11))]
    result = engine.schedule([task(1, duration_minutes=90)], ctx(), busy_slots=busy)
    # 9-10 is free but too short for 90min; must skip past the busy block
    assert result.scheduled[0].start_datetime == dt(DAY1, 11)
    assert result.scheduled[0].end_datetime == dt(DAY1, 12, 30)


def test_multiple_busy_periods():
    engine = SchedulingEngine()
    busy = [
        BusySlot(start_datetime=dt(DAY1, 10), end_datetime=dt(DAY1, 11)),
        BusySlot(start_datetime=dt(DAY1, 14), end_datetime=dt(DAY1, 15)),
    ]
    result = engine.schedule([task(1, duration_minutes=90)], ctx(), busy_slots=busy)
    assert result.scheduled[0].start_datetime == dt(DAY1, 11)
    assert result.scheduled[0].end_datetime == dt(DAY1, 12, 30)


def test_task_exactly_fits_between_busy_periods():
    engine = SchedulingEngine()
    busy = [
        BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 10)),
        BusySlot(start_datetime=dt(DAY1, 11), end_datetime=dt(DAY1, 17)),
    ]
    result = engine.schedule([task(1, duration_minutes=60)], ctx(), busy_slots=busy)
    assert result.scheduled[0].start_datetime == dt(DAY1, 10)
    assert result.scheduled[0].end_datetime == dt(DAY1, 11)


def test_task_cannot_fit_because_busy_periods_consume_the_day():
    engine = SchedulingEngine()
    busy = [BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 17))]
    result = engine.schedule([task(1, duration_minutes=30)], ctx(end=DAY1), busy_slots=busy)
    assert result.unscheduled_task_ids == [1]


# --- Deadlines ----------------------------------------------------

def test_deadline_after_available_slot_succeeds():
    engine = SchedulingEngine()
    result = engine.schedule([task(1, duration_minutes=60, deadline=dt(DAY1, 12))], ctx())
    assert result.scheduled[0].end_datetime == dt(DAY1, 10)


def test_task_exactly_finishes_at_deadline():
    engine = SchedulingEngine()
    result = engine.schedule([task(1, duration_minutes=60, deadline=dt(DAY1, 10))], ctx())
    assert result.scheduled[0].end_datetime == dt(DAY1, 10)


def test_task_would_finish_after_deadline_is_unscheduled():
    engine = SchedulingEngine()
    busy = [BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 10))]
    result = engine.schedule([task(1, duration_minutes=120, deadline=dt(DAY1, 11))], ctx(), busy_slots=busy)
    assert result.scheduled == []
    assert result.unscheduled_task_ids == [1]


def test_deadline_already_passed_relative_to_window_is_unscheduled():
    engine = SchedulingEngine()
    result = engine.schedule(
        [task(1, duration_minutes=60, deadline=dt(DAY1, 8))],  # before working hours even start
        ctx(),
    )
    assert result.unscheduled_task_ids == [1]


# --- Priority (weighted) strategy ----------------------------------------------------

def test_higher_priority_task_scheduled_first():
    engine = SchedulingEngine(strategy=WeightedPriorityStrategy())
    tasks = [task(1, score=50, duration_minutes=60), task(2, score=95, duration_minutes=60)]
    result = engine.schedule(tasks, ctx(work_start=time(9, 0), work_end=time(10, 0)))
    # Only room for one task; the higher-scored one must win the slot.
    by_id = {c.task_id: c for c in result.scheduled}
    assert 2 in by_id
    assert 1 in result.unscheduled_task_ids


def test_weighted_priority_tie_breaking_is_deterministic():
    engine = SchedulingEngine(strategy=WeightedPriorityStrategy())
    tasks = [task(2, score=50, duration_minutes=60), task(1, score=50, duration_minutes=60)]
    result1 = engine.schedule(tasks, ctx(work_start=time(9, 0), work_end=time(10, 0)))
    result2 = engine.schedule(list(reversed(tasks)), ctx(work_start=time(9, 0), work_end=time(10, 0)))
    assert [c.task_id for c in result1.scheduled] == [c.task_id for c in result2.scheduled] == [1]


# --- EDF strategy ----------------------------------------------------

def test_earlier_deadline_scheduled_first():
    engine = SchedulingEngine(strategy=EarliestDeadlineFirstStrategy())
    tasks = [
        task(1, duration_minutes=60, deadline=dt(DAY1, 17)),
        task(2, duration_minutes=60, deadline=dt(DAY1, 11)),
    ]
    result = engine.schedule(tasks, ctx(work_start=time(9, 0), work_end=time(10, 0)))
    assert 2 in [c.task_id for c in result.scheduled]
    assert 1 in result.unscheduled_task_ids


def test_edf_tasks_without_deadline_are_handled_after_deadlined_ones():
    engine = SchedulingEngine(strategy=EarliestDeadlineFirstStrategy())
    tasks = [task(1, duration_minutes=60, deadline=None), task(2, duration_minutes=60, deadline=dt(DAY1, 12))]
    ordered = engine.strategy.order_tasks(tasks)
    assert [t.task_id for t in ordered] == [2, 1]


# --- Dependencies ----------------------------------------------------

def test_dependent_task_starts_after_prerequisite():
    engine = SchedulingEngine()
    tasks = [task(1, duration_minutes=60), task(2, duration_minutes=60, dependencies=[1])]
    result = engine.schedule(tasks, ctx())
    by_id = {c.task_id: c for c in result.scheduled}
    assert by_id[2].start_datetime >= by_id[1].end_datetime


def test_dependency_chain_is_respected():
    engine = SchedulingEngine()
    tasks = [
        task(1, duration_minutes=60),
        task(2, duration_minutes=60, dependencies=[1]),
        task(3, duration_minutes=60, dependencies=[2]),
    ]
    result = engine.schedule(tasks, ctx())
    by_id = {c.task_id: c for c in result.scheduled}
    assert by_id[1].end_datetime <= by_id[2].start_datetime
    assert by_id[2].end_datetime <= by_id[3].start_datetime


def test_dependent_task_becomes_unscheduled_if_prerequisite_cannot_be_scheduled():
    engine = SchedulingEngine()
    tasks = [task(1, duration_minutes=481), task(2, duration_minutes=60, dependencies=[1])]
    result = engine.schedule(tasks, ctx())
    assert 1 in result.unscheduled_task_ids
    assert 2 in result.unscheduled_task_ids


def test_circular_dependency_within_batch_does_not_infinite_loop():
    engine = SchedulingEngine()
    tasks = [task(1, duration_minutes=60, dependencies=[2]), task(2, duration_minutes=60, dependencies=[1])]
    result = engine.schedule(tasks, ctx())
    assert set(result.unscheduled_task_ids) == {1, 2}
    assert result.scheduled == []


def test_dependency_outside_batch_is_ignored():
    engine = SchedulingEngine()
    result = engine.schedule([task(2, duration_minutes=60, dependencies=[999])], ctx())
    assert result.unscheduled_task_ids == []
    assert result.scheduled[0].task_id == 2


# --- Multiple days / horizon ----------------------------------------------------

def test_scheduling_across_configured_horizon():
    engine = SchedulingEngine()
    busy_day1 = [BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 17))]
    busy_day2 = [BusySlot(start_datetime=dt(DAY2, 9), end_datetime=dt(DAY2, 17))]
    result = engine.schedule([task(1, duration_minutes=60)], ctx(start=DAY1, end=DAY3), busy_slots=busy_day1 + busy_day2)
    assert result.scheduled[0].start_datetime == dt(DAY3, 9)


def test_task_cannot_be_scheduled_beyond_the_horizon():
    engine = SchedulingEngine()
    busy = [BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 17))]
    result = engine.schedule([task(1, duration_minutes=60)], ctx(start=DAY1, end=DAY1), busy_slots=busy)
    assert result.unscheduled_task_ids == [1]


# --- Determinism ----------------------------------------------------

def test_same_input_produces_identical_result():
    engine = SchedulingEngine()
    tasks = [task(1, score=90, duration_minutes=60), task(2, score=70, duration_minutes=30, dependencies=[1])]
    context = ctx(start=DAY1, end=DAY2)
    result1 = engine.schedule(tasks, context)
    result2 = engine.schedule(tasks, context)
    assert result1 == result2


# --- Edge cases ----------------------------------------------------

def test_zero_tasks():
    engine = SchedulingEngine()
    result = engine.schedule([], ctx())
    assert result.scheduled == []
    assert result.unscheduled_task_ids == []


def test_no_available_time_at_all():
    engine = SchedulingEngine()
    busy = [BusySlot(start_datetime=dt(DAY1, 9), end_datetime=dt(DAY1, 17))]
    result = engine.schedule([task(1, duration_minutes=15)], ctx(end=DAY1), busy_slots=busy)
    assert result.unscheduled_task_ids == [1]


def test_task_duration_exactly_equal_to_available_slot():
    engine = SchedulingEngine()
    result = engine.schedule([task(1, duration_minutes=480)], ctx(work_start=time(9, 0), work_end=time(17, 0)))
    assert result.scheduled[0].end_datetime == dt(DAY1, 17)


def test_task_with_no_deadline_is_schedulable():
    engine = SchedulingEngine()
    result = engine.schedule([task(1, duration_minutes=60, deadline=None)], ctx())
    assert result.unscheduled_task_ids == []


def test_multiple_tasks_with_identical_priority_and_deadline_are_deterministic():
    engine = SchedulingEngine()
    tasks = [task(2, score=50, duration_minutes=60, deadline=dt(DAY1, 17)), task(1, score=50, duration_minutes=60, deadline=dt(DAY1, 17))]
    result = engine.schedule(tasks, ctx(work_start=time(9, 0), work_end=time(10, 0)))
    assert [c.task_id for c in result.scheduled] == [1]
    assert result.unscheduled_task_ids == [2]


def test_horizon_with_no_working_time_leaves_tasks_unscheduled():
    with pytest.raises(Exception):
        # working_hours_end <= working_hours_start is rejected by the contract itself
        SchedulingContext(start_date=DAY1, end_date=DAY1, working_hours_start=time(17, 0), working_hours_end=time(17, 0))


def test_invalid_duration_is_rejected_by_contract():
    with pytest.raises(Exception):
        SchedulableTask(task_id=1, score=50, duration_minutes=0)


def test_missing_duration_results_in_unscheduled_task():
    engine = SchedulingEngine()
    result = engine.schedule([task(1, duration_minutes=None)], ctx())
    assert result.unscheduled_task_ids == [1]
