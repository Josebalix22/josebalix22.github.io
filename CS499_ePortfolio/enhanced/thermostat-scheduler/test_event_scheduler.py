"""
test_event_scheduler.py — Pytest suite for EventScheduler
==========================================================
CS 499 Capstone — Category Two: Algorithms and Data Structures

Tests use a fake clock (explicit current_time values passed to tick())
rather than time.time(), making every test deterministic regardless of
when it runs. This is the same test-double pattern used in the
Category One OOP refactor.

Run with:
    pytest test_event_scheduler.py -v
"""

import pytest
from event_scheduler import EventScheduler, ScheduledEvent


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def scheduler():
    """Return a fresh EventScheduler for each test."""
    return EventScheduler()


@pytest.fixture
def log():
    """Return a list used to record which callbacks fired."""
    return []


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestScheduledEvent:
    def test_order_by_fire_time(self):
        """Events compare by next_fire_time (order=True on dataclass)."""
        e1 = ScheduledEvent(next_fire_time=100.0, name="a", interval=10)
        e2 = ScheduledEvent(next_fire_time=200.0, name="b", interval=10)
        assert e1 < e2

    def test_equal_fire_times(self):
        """Two events with identical fire times are not less-than each other."""
        e1 = ScheduledEvent(next_fire_time=100.0, name="x", interval=5)
        e2 = ScheduledEvent(next_fire_time=100.0, name="y", interval=5)
        assert not (e1 < e2)
        assert not (e2 < e1)


class TestEventSchedulerBasics:
    def test_starts_empty(self, scheduler):
        """A new scheduler has no events."""
        assert scheduler.is_empty()
        assert scheduler.size() == 0

    def test_peek_empty_returns_none(self, scheduler):
        """Peek on an empty scheduler returns None."""
        assert scheduler.peek() is None

    def test_add_increases_size(self, scheduler):
        """Adding an event increments size."""
        scheduler.add("test", interval=10, callback=lambda: None, clock=0.0)
        assert scheduler.size() == 1

    def test_peek_returns_soonest(self, scheduler):
        """Peek returns the event with the smallest next_fire_time."""
        scheduler.add("slow", interval=30, callback=lambda: None, clock=0.0)
        scheduler.add("fast", interval=10, callback=lambda: None, clock=0.0)
        assert scheduler.peek().name == "fast"


class TestFiringAndRescheduling:
    def test_event_fires_at_correct_time(self, scheduler, log):
        """Event does not fire before its time; fires exactly at due time."""
        scheduler.add("update", interval=30,
                      callback=lambda: log.append("update"), clock=0.0)

        fired = scheduler.tick(current_time=29.0)
        assert fired == []
        assert log == []

        fired = scheduler.tick(current_time=30.0)
        assert fired == ["update"]
        assert log == ["update"]

    def test_recurring_event_reschedules(self, scheduler, log):
        """A recurring event fires repeatedly at its interval."""
        scheduler.add("serial", interval=30,
                      callback=lambda: log.append("serial"), clock=0.0)

        scheduler.tick(current_time=30.0)   # first fire
        scheduler.tick(current_time=60.0)   # second fire
        scheduler.tick(current_time=90.0)   # third fire

        assert log == ["serial", "serial", "serial"]

    def test_one_shot_event_not_rescheduled(self, scheduler, log):
        """An event with interval=None fires once and is not rescheduled."""
        event = ScheduledEvent(
            next_fire_time=10.0,
            name="once",
            interval=None,
            callback=lambda: log.append("once"),
        )
        import heapq
        heapq.heappush(scheduler._heap, event)

        scheduler.tick(current_time=10.0)
        assert log == ["once"]
        assert scheduler.is_empty()

    def test_multiple_events_fire_in_order(self, scheduler, log):
        """When multiple one-shot events are due, they fire in ascending fire-time order."""
        import heapq
        heapq.heappush(scheduler._heap,
            ScheduledEvent(10.0, "first",  None, lambda: log.append("first")))
        heapq.heappush(scheduler._heap,
            ScheduledEvent(20.0, "second", None, lambda: log.append("second")))
        heapq.heappush(scheduler._heap,
            ScheduledEvent(30.0, "third",  None, lambda: log.append("third")))

        scheduler.tick(current_time=30.0)
        assert log == ["first", "second", "third"]

    def test_no_drift_accumulation(self, scheduler, log):
        """Rescheduling from original fire time prevents drift."""
        scheduler.add("nodrift", interval=10,
                      callback=lambda: log.append("nodrift"), clock=0.0)

        # Tick late — at 15 instead of 10
        scheduler.tick(current_time=15.0)
        # Next fire should be at 20 (10 + 10), not 25 (15 + 10)
        assert scheduler.peek().next_fire_time == 20.0


class TestEdgeCases:
    def test_tick_empty_scheduler(self, scheduler):
        """Ticking an empty scheduler returns an empty list without error."""
        result = scheduler.tick(current_time=9999.0)
        assert result == []

    def test_simultaneous_events_all_fire(self, scheduler, log):
        """Two events with the same fire time both fire in one tick."""
        scheduler.add("a", interval=10,
                      callback=lambda: log.append("a"), clock=0.0)
        scheduler.add("b", interval=10,
                      callback=lambda: log.append("b"), clock=0.0)

        fired = scheduler.tick(current_time=10.0)
        assert len(fired) == 2
        assert set(fired) == {"a", "b"}

    def test_peek_does_not_remove(self, scheduler):
        """Calling peek does not remove the event from the heap."""
        scheduler.add("check", interval=5, callback=lambda: None, clock=0.0)
        scheduler.peek()
        assert scheduler.size() == 1
