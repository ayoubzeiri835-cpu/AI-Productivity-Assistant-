from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.conflict import Conflict, ConflictType
from app.schemas.scheduling import BusySlot, ScheduleCandidate
from app.services.conflict_detection import ConflictDetector


def dt(hour, minute=0):
    return datetime(2026, 6, 15, hour, minute, tzinfo=timezone.utc)


def slot(task_id, start_h, end_h, score=50.0, start_m=0, end_m=0):
    return ScheduleCandidate(task_id=task_id, start_datetime=dt(start_h, start_m), end_datetime=dt(end_h, end_m), score=score)


def busy(start_h, end_h, start_m=0, end_m=0, source=None, event_id=None, task_id=None):
    return BusySlot(
        start_datetime=dt(start_h, start_m),
        end_datetime=dt(end_h, end_m),
        source=source,
        event_id=event_id,
        task_id=task_id,
    )


# --- Basic overlap ----------------------------------------------------

def test_partial_overlap_is_a_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 10)], [busy(9, 10, start_m=30)])
    assert result.has_conflicts
    assert len(result.conflicts) == 1


def test_event_completely_inside_task_is_a_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 11)], [busy(10, 10, end_m=30)])
    assert result.has_conflicts


def test_task_completely_inside_event_is_a_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 10, 10, end_m=30)], [busy(9, 11)])
    assert result.has_conflicts


def test_exact_same_interval_is_a_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 10)], [busy(9, 10)])
    assert result.has_conflicts
    assert len(result.conflicts) == 1


def test_no_overlap_is_not_a_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 10)], [busy(11, 12)])
    assert not result.has_conflicts
    assert result.conflicts == []


def test_adjacent_intervals_are_not_a_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 10)], [busy(10, 11)])
    assert not result.has_conflicts


def test_adjacent_intervals_reverse_order_are_not_a_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 10, 11)], [busy(9, 10)])
    assert not result.has_conflicts


# --- Multiple events ----------------------------------------------------

def test_one_task_conflicts_with_multiple_events():
    detector = ConflictDetector()
    busy_slots = [busy(9, 9, end_m=15), busy(9, 9, start_m=40, end_m=50)]
    result = detector.detect([slot(1, 9, 11)], busy_slots)
    assert len(result.conflicts) == 2
    assert all(c.task_id == 1 for c in result.conflicts)


def test_multiple_tasks_conflict_with_one_event():
    detector = ConflictDetector()
    event = busy(9, 11)
    result = detector.detect([slot(1, 9, 10), slot(2, 10, 11)], [event])
    assert len(result.conflicts) == 2
    task_ids = {c.task_id for c in result.conflicts}
    assert task_ids == {1, 2}


def test_multiple_tasks_and_events_all_reported():
    detector = ConflictDetector()
    events = [busy(9, 10), busy(13, 14)]
    tasks = [slot(1, 9, 10), slot(2, 13, 14), slot(3, 16, 17)]
    result = detector.detect(tasks, events)
    conflicting_task_ids = {c.task_id for c in result.conflicts}
    assert conflicting_task_ids == {1, 2}


# --- Task-to-task conflicts ----------------------------------------------------

def test_overlapping_tasks_conflict():
    detector = ConflictDetector()
    task_a = slot(1, 9, 10)
    task_b = slot(2, 9, 10, start_m=30, end_m=30)
    result = detector.detect([task_a, task_b], [])
    assert result.has_conflicts
    assert len(result.conflicts) == 1
    conflict = result.conflicts[0]
    assert conflict.conflict_type == ConflictType.SCHEDULED_TASK
    assert conflict.task_id == 1
    assert conflict.conflicting_task_id == 2


def test_non_overlapping_tasks_do_not_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 10), slot(2, 11, 12)], [])
    assert not result.has_conflicts


def test_touching_task_boundaries_do_not_conflict():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 10), slot(2, 10, 11)], [])
    assert not result.has_conflicts


def test_duplicate_pair_conflict_is_not_reported_twice():
    detector = ConflictDetector()
    task_a = slot(1, 9, 11)
    task_b = slot(2, 9, 10, start_m=30, end_m=30)
    result = detector.detect([task_a, task_b], [])
    assert len(result.conflicts) == 1
    # canonical ordering: lower task_id is the "task_id", higher is "conflicting_task_id"
    assert result.conflicts[0].task_id == 1
    assert result.conflicts[0].conflicting_task_id == 2


def test_three_overlapping_tasks_produce_one_conflict_per_pair():
    detector = ConflictDetector()
    tasks = [
        slot(1, 9, 11),
        slot(2, 10, 12),
        slot(3, 10, 11, start_m=30, end_m=30),
    ]
    result = detector.detect(tasks, [])
    pairs = {(c.task_id, c.conflicting_task_id) for c in result.conflicts}
    assert pairs == {(1, 2), (1, 3), (2, 3)}


# --- Calendar events ----------------------------------------------------

def test_task_vs_calendar_event_conflict_reports_event_id():
    detector = ConflictDetector()
    event = busy(9, 10, source="calendar_event", event_id=42)
    task = slot(1, 9, 10, start_m=30, end_m=30)
    result = detector.detect([task], [event])
    assert result.has_conflicts
    conflict = result.conflicts[0]
    assert conflict.conflict_type == ConflictType.CALENDAR_EVENT
    assert conflict.conflicting_event_id == 42
    assert conflict.conflicting_task_id is None


def test_task_with_no_conflict_against_calendar_events():
    detector = ConflictDetector()
    event = busy(13, 14, source="calendar_event", event_id=1)
    result = detector.detect([slot(1, 9, 10)], [event])
    assert not result.has_conflicts


def test_multiple_calendar_events_all_checked():
    detector = ConflictDetector()
    events = [busy(9, 10, source="calendar_event", event_id=1), busy(9, 10, source="calendar_event", event_id=2)]
    result = detector.detect([slot(1, 9, 10)], events)
    assert len(result.conflicts) == 2
    event_ids = {c.conflicting_event_id for c in result.conflicts}
    assert event_ids == {1, 2}


def test_busy_slot_marked_as_scheduled_task_reports_task_id_not_event_id():
    detector = ConflictDetector()
    fixed_task_busy = busy(9, 10, source="scheduled_task", task_id=99)
    result = detector.detect([slot(1, 9, 10)], [fixed_task_busy])
    conflict = result.conflicts[0]
    assert conflict.conflict_type == ConflictType.SCHEDULED_TASK
    assert conflict.conflicting_task_id == 99
    assert conflict.conflicting_event_id is None


# --- Invalid intervals ----------------------------------------------------

def test_schedule_candidate_start_equals_end_is_rejected():
    with pytest.raises(ValidationError):
        ScheduleCandidate(task_id=1, start_datetime=dt(9), end_datetime=dt(9), score=1)


def test_schedule_candidate_end_before_start_is_rejected():
    with pytest.raises(ValidationError):
        ScheduleCandidate(task_id=1, start_datetime=dt(10), end_datetime=dt(9), score=1)


def test_busy_slot_end_before_start_is_rejected():
    with pytest.raises(ValidationError):
        BusySlot(start_datetime=dt(10), end_datetime=dt(9))


def test_conflict_end_before_start_is_rejected():
    with pytest.raises(ValidationError):
        Conflict(task_id=1, start_datetime=dt(10), end_datetime=dt(9), conflict_type=ConflictType.CALENDAR_EVENT)


# --- Determinism ----------------------------------------------------

def test_same_input_produces_identical_ordered_result():
    detector = ConflictDetector()
    task_1 = slot(1, 9, 10, start_m=30, end_m=30)
    tasks = [slot(2, 9, 10), task_1]
    events = [busy(9, 10, start_m=45, source="calendar_event", event_id=5)]
    result1 = detector.detect(tasks, events)
    result2 = detector.detect(tasks, events)
    assert result1 == result2


# --- Edge cases ----------------------------------------------------

def test_zero_proposed_tasks():
    detector = ConflictDetector()
    result = detector.detect([], [busy(9, 10)])
    assert not result.has_conflicts


def test_zero_busy_slots():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 10)], [])
    assert not result.has_conflicts


def test_zero_conflicts_returns_empty_list_and_false_flag():
    detector = ConflictDetector()
    result = detector.detect([slot(1, 9, 10)], [busy(11, 12)])
    assert result.has_conflicts is False
    assert result.conflicts == []


def test_multiple_overlapping_busy_slots_each_checked_independently():
    detector = ConflictDetector()
    events = [
        busy(9, 10, source="calendar_event", event_id=1),
        busy(9, 10, start_m=30, source="calendar_event", event_id=2),
    ]
    result = detector.detect([slot(1, 9, 10)], events)
    # the two calendar events overlap each other, but that is out of scope;
    # both must still be reported as conflicting with the proposed task.
    assert len(result.conflicts) == 2


def test_multiple_conflicts_involving_the_same_task():
    detector = ConflictDetector()
    events = [
        busy(9, 9, end_m=15, source="calendar_event", event_id=1),
        busy(9, 9, start_m=45, end_m=50, source="calendar_event", event_id=2),
    ]
    task = slot(1, 9, 11)
    result = detector.detect([task], events)
    assert len(result.conflicts) == 2
    assert all(c.task_id == 1 for c in result.conflicts)
