"""
validation.py: explicit validation of every value before it can reach the database.

Three layers, because each catches something the others miss:
  1. JSON Schema (structure, types, ranges, no unknown fields).
  2. Python checks the schema cannot express or handles loosely:
       - NaN and Infinity (they pass "minimum"/"maximum" because every comparison is False),
       - a trailing newline (the "$" in a regex matches just before it),
       - impossible calendar dates such as 2026-02-30.
  3. DynamoDB's own condition expression on the write (see store.py).
"""

import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from jsonschema import Draft202012Validator

from .interface import TelemetryValidationError

_SCHEMA = json.loads(
    Path(__file__).with_name("telemetry_event.schema.json").read_text(encoding="utf-8")
)
Draft202012Validator.check_schema(_SCHEMA)  # fail at import time if the schema itself is broken
_VALIDATOR = Draft202012Validator(_SCHEMA)

# fullmatch, not search/match: no trailing characters of any kind are allowed.
DEVICE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
NUMERIC_FIELDS = ("currentTemp", "setPoint")
_MAX_MESSAGE = 200  # never echo an unbounded attacker-controlled string into logs


def _clip(text: str) -> str:
    return text if len(text) <= _MAX_MESSAGE else text[:_MAX_MESSAGE] + "..."


def _timestamp_problem(value: str) -> str:
    """Return a problem description, or '' if the timestamp is valid."""
    if not TIMESTAMP_RE.fullmatch(value):
        return "must look like 2026-12-11T22:24:00.123Z"
    try:
        datetime.strptime(value, TIMESTAMP_FORMAT)
    except ValueError:
        return "is not a real calendar date and time"
    return ""


def require_device_id(value: Any) -> str:
    """Validate a deviceId used as a query parameter."""
    if not isinstance(value, str) or not DEVICE_ID_RE.fullmatch(value):
        raise TelemetryValidationError(["deviceId: must be 1-64 letters, digits, '_' or '-'"])
    return value


def require_timestamp(value: Any, field: str = "timestamp") -> str:
    """Validate a timestamp used as a query parameter."""
    problem = _timestamp_problem(value) if isinstance(value, str) else "must be a string"
    if problem:
        raise TelemetryValidationError([f"{field}: {problem}"])
    return value


def validate_event(event: Any) -> Dict[str, Any]:
    """Return the event unchanged if valid; otherwise raise TelemetryValidationError.

    All problems are collected and reported together, not just the first.
    """
    if not isinstance(event, dict):
        raise TelemetryValidationError(["event: must be a JSON object (dict)"])

    problems: List[str] = []
    for err in sorted(_VALIDATOR.iter_errors(event), key=lambda e: [str(p) for p in e.path]):
        location = ".".join(str(p) for p in err.path) or "event"
        problems.append(_clip(f"{location}: {err.message}"))

    if not problems:  # the checks below assume the right types, so run them second
        for name in NUMERIC_FIELDS:
            if not math.isfinite(event[name]):
                problems.append(f"{name}: must be a finite number")
        if not DEVICE_ID_RE.fullmatch(event["deviceId"]):
            problems.append("deviceId: must be 1-64 letters, digits, '_' or '-'")
        problem = _timestamp_problem(event["timestamp"])
        if problem:
            problems.append(f"timestamp: {problem}")

    if problems:
        raise TelemetryValidationError(problems)
    return event
