"""Validation tests: every way a bad value could try to reach the database."""
import copy
import math

import pytest

from telemetry.interface import TelemetryValidationError
from telemetry.validation import require_device_id, require_timestamp, validate_event

GOOD = {
    "deviceId": "thermostat-001",
    "timestamp": "2026-12-11T22:24:00.123Z",
    "currentTemp": 68.4,
    "setPoint": 70.0,
    "heatOn": True,
    "elapsed": 42,
}


def event(**changes):
    e = copy.deepcopy(GOOD)
    e.update(changes)
    return e


def problems_for(bad):
    with pytest.raises(TelemetryValidationError) as caught:
        validate_event(bad)
    return caught.value.problems


def test_valid_event_is_returned_unchanged():
    assert validate_event(event()) == GOOD


@pytest.mark.parametrize("field", list(GOOD))
def test_every_required_field_is_enforced(field):
    bad = event()
    del bad[field]
    assert any(field in p for p in problems_for(bad))


def test_unknown_field_is_rejected_so_callers_cannot_inject_attributes():
    assert problems_for(event(categorySlug="heating"))   # the store sets this itself
    assert problems_for(event(created_at="2020-01-01T00:00:00.000Z"))
    assert problems_for(event(extra="x"))


@pytest.mark.parametrize("value", [None, "68", [68], {"a": 1}, True])
def test_currentTemp_must_be_a_real_number(value):
    assert problems_for(event(currentTemp=value))        # True must not pass as 1


def test_nan_is_rejected_by_the_explicit_finite_check():
    # NaN passes min/max in plain JSON Schema because every comparison is False,
    # so only the explicit math.isfinite check stops it.
    assert any("finite" in p for p in problems_for(event(currentTemp=math.nan)))
    assert any("finite" in p for p in problems_for(event(setPoint=math.nan)))


@pytest.mark.parametrize("value", [math.inf, -math.inf])
def test_infinity_is_rejected(value):
    assert problems_for(event(currentTemp=value))
    assert problems_for(event(setPoint=value))


@pytest.mark.parametrize("temp", [-40.1, 150.1])
def test_currentTemp_out_of_range(temp):
    assert problems_for(event(currentTemp=temp))


@pytest.mark.parametrize("temp", [-40, 150])
def test_currentTemp_range_boundaries_are_inclusive(temp):
    validate_event(event(currentTemp=temp))


@pytest.mark.parametrize("sp", [34.9, 100.1])
def test_setPoint_out_of_range(sp):
    assert problems_for(event(setPoint=sp))


@pytest.mark.parametrize("value", ["true", 1, 0, None])
def test_heatOn_must_be_a_boolean(value):
    assert problems_for(event(heatOn=value))


@pytest.mark.parametrize("value", [-1, 1.5, "7", True, 2147483648])
def test_elapsed_must_be_a_bounded_non_negative_integer(value):
    assert problems_for(event(elapsed=value))


@pytest.mark.parametrize("device_id", [
    "", "has space", "semi;colon", "../etc", "SUMMARY#HOURLY", "a" * 65, "dev\n", "dév", None, 123,
])
def test_bad_device_ids(device_id):
    assert problems_for(event(deviceId=device_id))


def test_device_id_with_trailing_newline_is_rejected():
    # "$" in a regex matches just before a trailing newline; fullmatch does not.
    assert any("deviceId" in p for p in problems_for(event(deviceId="thermostat-001\n")))


@pytest.mark.parametrize("ts", [
    "2026-12-11 22:24:00.123Z",      # space instead of T
    "2026-12-11T22:24:00Z",           # no milliseconds (would break string ordering)
    "2026-12-11T22:24:00.12Z",
    "2026-12-11T22:24:00.123+00:00",  # offset instead of Z
    "2026-12-11T22:24:00.123Z\n",
    "",
    None,
])
def test_bad_timestamp_formats(ts):
    assert problems_for(event(timestamp=ts))


@pytest.mark.parametrize("ts", ["2026-02-30T10:00:00.000Z", "2026-13-01T10:00:00.000Z", "2026-12-11T25:00:00.000Z"])
def test_impossible_dates_are_rejected_even_when_the_format_matches(ts):
    assert any("calendar" in p for p in problems_for(event(timestamp=ts)))


@pytest.mark.parametrize("not_a_dict", [None, "text", 5, [GOOD], (GOOD,)])
def test_event_must_be_a_dict(not_a_dict):
    assert problems_for(not_a_dict) == ["event: must be a JSON object (dict)"]


def test_all_problems_are_reported_together():
    problems = problems_for(event(currentTemp="hot", heatOn="yes", elapsed=-5))
    assert len(problems) >= 3


def test_error_messages_do_not_echo_unbounded_input():
    problems = problems_for(event(deviceId="x" * 5000))
    assert all(len(p) < 400 for p in problems)


def test_query_parameter_helpers():
    assert require_device_id("thermostat-001") == "thermostat-001"
    assert require_timestamp("2026-12-11T22:24:00.123Z") == "2026-12-11T22:24:00.123Z"
    with pytest.raises(TelemetryValidationError):
        require_device_id("a b")
    with pytest.raises(TelemetryValidationError):
        require_timestamp("yesterday", "start")
