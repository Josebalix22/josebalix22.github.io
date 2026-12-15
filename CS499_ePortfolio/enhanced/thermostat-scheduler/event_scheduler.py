"""
event_scheduler.py — Min-Heap Event Scheduler
==============================================
CS 499 Capstone — Category Two: Algorithms and Data Structures
Enhancement of Thermostat.py (CS 350)

This module replaces the polling-counter technique used in the original
Thermostat.py manageMyDisplay() method with a min-heap priority queue.

Original approach (polling counter):
    counter = 1
    if (counter % 30) == 0:
        send_serial_update()

The polling counter requires a known, stable loop frequency to remain
accurate and produces O(n) lookup behavior as the number of pending
events grows — every counter must be inspected on every loop iteration.

Replacement (min-heap):
    The EventScheduler maintains a min-heap ordered by next_fire_time
    (Unix timestamp). The soonest-due event is always at index 0.

Big-O Comparison Table:
┌─────────────────┬─────────────────────┬──────────────────────┐
│ Operation       │ Polling Counter     │ Min-Heap Scheduler   │
├─────────────────┼─────────────────────┼──────────────────────┤
│ Peek next event │ O(n) — scan all     │ O(1) — index 0       │
│ Fire event      │ O(n) — scan all     │ O(log n) — heappop   │
│ Reschedule      │ O(n) — scan all     │ O(log n) — heappush  │
│ Add new event   │ O(1) — new counter  │ O(log n) — heappush  │
└─────────────────┴─────────────────────┴──────────────────────┘

Where n = number of scheduled events. In a thermostat system n is
typically 2–8, making the asymptotic difference negligible in
practice — but the min-heap approach is correct regardless of loop
frequency and scales cleanly if the number of events grows.
"""

import heapq
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass(order=True)
class ScheduledEvent:
    """
    Represents a single scheduled event in the min-heap.

    The order=True parameter causes Python's @dataclass decorator to
    automatically generate __lt__, __le__, __gt__, and __ge__ methods
    that compare ScheduledEvent objects by their fields in declaration
    order. Because next_fire_time is the first field, the heap is
    ordered by soonest fire time — which is exactly the invariant
    heapq requires.

    Without order=True, heapq would raise TypeError when attempting
    to compare two ScheduledEvent objects.

    Fields:
        next_fire_time  Unix timestamp (float) of the next scheduled fire.
                        Listed first so it determines comparison order.
        name            Human-readable identifier for this event.
        interval        Seconds between firings. None = one-shot event.
        callback        Callable executed when the event fires.
                        Excluded from ordering to avoid comparison errors
                        on non-comparable callables.
    """
    next_fire_time: float
    name: str = field(compare=False)
    interval: Optional[float] = field(default=None, compare=False)
    callback: Callable = field(default=lambda: None, compare=False)


class EventScheduler:
    """
    Min-heap based event scheduler.

    Maintains a heap of ScheduledEvent objects ordered by next_fire_time.
    Provides O(1) peek at the soonest event and O(log n) fire/reschedule
    operations.

    Usage:
        scheduler = EventScheduler()
        scheduler.add("serial_update", interval=30, callback=send_status)
        scheduler.add("display_toggle", interval=10, callback=toggle_display)

        # In the main loop:
        while running:
            scheduler.tick(time.time())
            time.sleep(1)
    """

    def __init__(self):
        self._heap: list[ScheduledEvent] = []

    def add(self, name: str, interval: float, callback: Callable,
            clock: float = None) -> None:
        """
        Schedule a recurring event.

        Args:
            name:      Identifier for this event.
            interval:  Seconds between firings.
            callback:  Function to call when the event fires.
            clock:     Current time (Unix timestamp). Defaults to now.
                       Accepts a float for deterministic testing.
        """
        import time
        now = clock if clock is not None else time.time()
        event = ScheduledEvent(
            next_fire_time=now + interval,
            name=name,
            interval=interval,
            callback=callback,
        )
        heapq.heappush(self._heap, event)

    def peek(self) -> Optional[ScheduledEvent]:
        """
        Return the soonest-due event without removing it. O(1).

        Returns None if the heap is empty.
        """
        return self._heap[0] if self._heap else None

    def tick(self, current_time: float) -> list[str]:
        """
        Fire all events whose next_fire_time <= current_time.

        Fired recurring events are rescheduled by pushing a new
        ScheduledEvent back onto the heap (O(log n) per event).
        One-shot events (interval=None) are discarded after firing.

        Args:
            current_time:  Current Unix timestamp (float).
                           Accepting it as a parameter rather than
                           calling time.time() internally makes the
                           scheduler fully testable with a fake clock.

        Returns:
            List of event names that fired this tick (for logging/testing).
        """
        fired = []
        while self._heap and self._heap[0].next_fire_time <= current_time:
            event = heapq.heappop(self._heap)
            event.callback()
            fired.append(event.name)
            if event.interval is not None:
                # Reschedule: add interval to the original fire time
                # (not to current_time) to prevent drift accumulation.
                rescheduled = ScheduledEvent(
                    next_fire_time=event.next_fire_time + event.interval,
                    name=event.name,
                    interval=event.interval,
                    callback=event.callback,
                )
                heapq.heappush(self._heap, rescheduled)
        return fired

    def size(self) -> int:
        """Return the number of events currently in the scheduler."""
        return len(self._heap)

    def is_empty(self) -> bool:
        """Return True if no events are scheduled."""
        return len(self._heap) == 0
