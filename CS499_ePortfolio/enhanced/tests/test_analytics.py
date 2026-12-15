"""Analytics tests: the pure aggregation, the window logic, and the Lambda flow end to end."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from fakes import FakeTable
from telemetry import analytics
from telemetry.analytics import (
    SUMMARY_DEVICE_ID,
    previous_hour_window,
    run_hourly_summary,
    summarize,
)
from telemetry.store import DynamoTelemetryStore, utc_timestamp

NOW = datetime(2026, 12, 11, 23, 5, 0, tzinfo=timezone.utc)   # run at 23:05 -> summarize 22:00-23:00
W_START, W_END = "2026-12-11T22:00:00.000Z", "2026-12-11T22:59:59.999Z"


def item(device, temp, heat):
    return {"deviceId": device, "currentTemp": Decimal(str(temp)), "heatOn": heat}


def event(ts, device="a", temp=68.0, heat=True):
    return {"deviceId": device, "timestamp": ts, "currentTemp": temp,
            "setPoint": 70.0, "heatOn": heat, "elapsed": 1}


# ------------------------------------------------------------- pure aggregation

def test_summarize_computes_counts_duty_cycle_and_temperatures():
    s = summarize([item("a", 66, True), item("a", 70, False), item("b", 68, True), item("b", 72, True)],
                  W_START, W_END)
    assert (s["eventCount"], s["heatingCount"], s["idleCount"]) == (4, 3, 1)
    assert s["dutyCycle"] == Decimal("0.7500")
    assert s["avgTemp"] == Decimal("69.00")
    assert (s["minTemp"], s["maxTemp"]) == (Decimal("66"), Decimal("72"))
    assert s["deviceCounts"] == {"a": 2, "b": 2}
    assert s["deviceId"] == SUMMARY_DEVICE_ID and s["timestamp"] == W_START


def test_summarize_rounds_half_up_to_two_places():
    s = summarize([item("a", "68.01", True), item("a", "68.02", True)], W_START, W_END)
    assert s["avgTemp"] == Decimal("68.02")     # 68.015 -> 68.02


def test_summarize_empty_window_has_no_division_by_zero_and_no_invented_stats():
    s = summarize([], W_START, W_END)
    assert s["eventCount"] == 0 and s["dutyCycle"] == Decimal(0)
    assert not {"avgTemp", "minTemp", "maxTemp"} & set(s)


# ------------------------------------------------------------------- windows

def test_previous_hour_window_is_the_last_complete_hour():
    start, end = previous_hour_window(NOW)
    assert (start.hour, end.hour) == (22, 23) and start.minute == 0 and end.minute == 0


def test_window_crosses_midnight_correctly():
    start, end = previous_hour_window(datetime(2026, 12, 12, 0, 30, tzinfo=timezone.utc))
    assert utc_timestamp(start) == "2026-12-11T23:00:00.000Z"
    assert utc_timestamp(end) == "2026-12-12T00:00:00.000Z"


def test_window_converts_other_time_zones_to_utc():
    from datetime import timedelta
    central = timezone(timedelta(hours=-6))
    start, _ = previous_hour_window(datetime(2026, 12, 11, 17, 5, tzinfo=central))   # = 23:05 UTC
    assert utc_timestamp(start) == "2026-12-11T22:00:00.000Z"


# ---------------------------------------------------------- full flow (fake table)

def build_store(created_stamps):
    """Create a store whose clock hands out the given created_at values in order."""
    table = FakeTable()
    stamps = iter(created_stamps)
    return DynamoTelemetryStore(table, clock=lambda: next(stamps)), table


def test_run_hourly_summary_reads_only_the_window_and_writes_one_summary():
    store, table = build_store([
        "2026-12-11T21:59:59.999Z",    # before the window
        "2026-12-11T22:00:00.000Z",    # first instant of the window
        "2026-12-11T22:30:00.000Z",
        "2026-12-11T22:59:59.999Z",    # last instant of the window
        "2026-12-11T23:00:00.000Z",    # after the window
    ])
    store.store(event("2026-12-11T21:59:59.000Z", temp=60, heat=True))
    store.store(event("2026-12-11T22:00:00.000Z", temp=66, heat=True))
    store.store(event("2026-12-11T22:30:00.000Z", device="b", temp=70, heat=False))
    store.store(event("2026-12-11T22:59:59.000Z", temp=68, heat=True))
    store.store(event("2026-12-11T23:00:00.000Z", temp=99, heat=True))

    summary = run_hourly_summary(store, NOW)

    assert summary["eventCount"] == 3
    assert summary["avgTemp"] == Decimal("68.00")
    assert summary["timestamp"] == W_START and summary["windowEnd"] == W_END
    assert table.items[(SUMMARY_DEVICE_ID, W_START)] == summary


def test_the_summary_uses_the_gsi_and_never_a_scan():
    store, table = build_store(["2026-12-11T22:10:00.000Z"])
    store.store(event("2026-12-11T22:10:00.000Z"))
    run_hourly_summary(store, NOW)
    assert all(call["IndexName"] == "category-created-index" for call in table.query_calls)
    assert not hasattr(table, "scan")


def test_rerunning_the_same_hour_overwrites_instead_of_duplicating():
    store, table = build_store(["2026-12-11T22:10:00.000Z"])
    store.store(event("2026-12-11T22:10:00.000Z"))
    run_hourly_summary(store, NOW)
    run_hourly_summary(store, NOW)
    summaries = [k for k in table.items if k[0] == SUMMARY_DEVICE_ID]
    assert len(summaries) == 1


def test_summary_items_are_invisible_to_the_category_index():
    """Sparse index: the job cannot read its own output."""
    store, table = build_store(["2026-12-11T22:10:00.000Z"])
    store.store(event("2026-12-11T22:10:00.000Z"))
    run_hourly_summary(store, NOW)
    rows = store.query_category("heating", "2026-12-11T00:00:00.000Z", "2026-12-11T23:59:59.999Z")
    assert all(not r["deviceId"].startswith("SUMMARY#") for r in rows)


def test_empty_hour_still_writes_a_zero_summary():
    store, table = build_store([])
    summary = run_hourly_summary(store, NOW)
    assert summary["eventCount"] == 0
    assert (SUMMARY_DEVICE_ID, W_START) in table.items


# ------------------------------------------------------------------- handler

def test_handler_returns_json_safe_values_and_uses_the_event_time(monkeypatch):
    store, table = build_store(["2026-12-11T22:10:00.000Z"])
    store.store(event("2026-12-11T22:10:00.000Z"))
    monkeypatch.setenv("TELEMETRY_TABLE", "ThermostatTelemetry")
    monkeypatch.setattr(DynamoTelemetryStore, "from_table_name", classmethod(lambda cls, name, region_name=None: store))

    result = analytics.handler({"time": "2026-12-11T23:00:00Z"}, None)

    assert result == {"windowStart": W_START, "windowEnd": W_END, "eventCount": 1}


def test_handler_falls_back_to_now_when_the_event_has_no_usable_time(monkeypatch):
    for bad in ({}, {"time": "garbage"}, {"time": None}, None):
        assert analytics._event_time(bad).tzinfo is not None


def test_handler_takes_the_table_name_from_the_environment_only(monkeypatch):
    monkeypatch.delenv("TELEMETRY_TABLE", raising=False)
    with pytest.raises(KeyError):
        analytics.handler({"table": "SomeoneElsesTable"}, None)   # an event cannot redirect it
