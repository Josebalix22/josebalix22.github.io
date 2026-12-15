"""
interface.py: the contract between the thermostat controller and any telemetry back end.

The controller depends only on this module. Whether records go to DynamoDB, to
memory (tests), or somewhere else is a deployment decision, not a controller
decision (dependency inversion, same pattern as Sensor and Heater in Category One).
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, Iterable


class TelemetryError(Exception):
    """Base class for every error the telemetry layer raises on purpose.

    The controller catches this one type so that a telemetry problem can never
    stop the control loop, while genuine programming errors still surface.
    """


class TelemetryValidationError(TelemetryError, ValueError):
    """The event failed validation. Nothing was written."""

    def __init__(self, problems: Iterable[str]):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


class DuplicateEventError(TelemetryError):
    """A record with the same deviceId and timestamp already exists."""


class TelemetryStorageError(TelemetryError):
    """The back end failed (network, throttling, permissions, ...)."""


class TelemetryStore(ABC):
    """Anything the controller can hand a telemetry event to."""

    @abstractmethod
    def store(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and persist one event; return the stored record.

        Raises:
            TelemetryValidationError: event is malformed (nothing written).
            DuplicateEventError: the (deviceId, timestamp) key already exists.
            TelemetryStorageError: the back end could not complete the write.
        """
