"""
analytics.py: hourly telemetry summary (AWS Lambda, triggered by an EventBridge schedule).

Design notes
  * The aggregation (`summarize`) is a pure function, so it is tested without AWS.
  * It reads through the category GSI (access pattern B), never with a table Scan.
  * The window is the previous *complete* hour in UTC, selected on created_at
    (ingestion time). Late-arriving data therefore lands in the hour it arrived.
  * The summary key is deterministic (SUMMARY#HOURLY + window start), so a retried
    or duplicated invocation overwrites the same record instead of adding a second one.
  * Scaling limit: one device at 1 Hz is 3,600 records per hour, which is fine for a
    handful of devices in a 60-second Lambda. A large fleet should aggregate
    incrementally (e.g., DynamoDB Streams) instead of re-reading the whole hour.
"""

import os
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Iterable, Tuple

from .store import (
    CATEGORY_HEATING,
    CATEGORY_IDLE,
    SUMMARY_PREFIX,
    DynamoTelemetryStore,
    utc_timestamp,
)

SUMMARY_DEVICE_ID = SUMMARY_PREFIX + "HOURLY"
_TWO_PLACES = Decimal("0.01")
_FOUR_PLACES = Decimal("0.0001")


def previous_hour_window(now: datetime) -> Tuple[datetime, datetime]:
    """Return (start, end) of the last complete UTC hour; start inclusive, end exclusive."""
    end = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return end - timedelta(hours=1), end


def summarize(items: Iterable[Dict[str, Any]], window_start: str, window_end: str) -> Dict[str, Any]:
    """Aggregate raw telemetry items into one summary record. Safe on an empty window."""
    items = list(items)
    count = len(items)
    heating = sum(1 for item in items if item["heatOn"])

    device_counts: Dict[str, int] = {}
    for item in items:
        device_counts[item["deviceId"]] = device_counts.get(item["deviceId"], 0) + 1

    summary: Dict[str, Any] = {
        "deviceId": SUMMARY_DEVICE_ID,
        "timestamp": window_start,
        "windowEnd": window_end,
        "eventCount": count,
        "heatingCount": heating,
        "idleCount": count - heating,
        "dutyCycle": Decimal(0),
        "deviceCounts": device_counts,
    }
    if count:  # avoid dividing by zero and avoid inventing statistics for an empty hour
        temps = [Decimal(str(item["currentTemp"])) for item in items]
        summary["dutyCycle"] = (Decimal(heating) / Decimal(count)).quantize(_FOUR_PLACES, ROUND_HALF_UP)
        summary["avgTemp"] = (sum(temps) / Decimal(count)).quantize(_TWO_PLACES, ROUND_HALF_UP)
        summary["minTemp"] = min(temps)
        summary["maxTemp"] = max(temps)
    return summary


def run_hourly_summary(store: DynamoTelemetryStore, now: datetime) -> Dict[str, Any]:
    """Summarize the previous complete hour and write the result. Returns the summary."""
    start, end = previous_hour_window(now)
    window_start = utc_timestamp(start)
    window_end = utc_timestamp(end - timedelta(milliseconds=1))  # BETWEEN is inclusive

    items = store.query_category(CATEGORY_HEATING, window_start, window_end)
    items += store.query_category(CATEGORY_IDLE, window_start, window_end)

    summary = summarize(items, window_start, window_end)
    store.put_summary(summary)
    return summary


def _event_time(event: Any) -> datetime:
    """Use the scheduler's own timestamp when present so a retry targets the same hour."""
    try:
        return datetime.fromisoformat(str(event["time"]).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (KeyError, TypeError, ValueError):
        return datetime.now(timezone.utc)


def handler(event: Any, context: Any) -> Dict[str, Any]:
    """Lambda entry point. Table name comes from the environment, never from the event."""
    store = DynamoTelemetryStore.from_table_name(os.environ["TELEMETRY_TABLE"])
    summary = run_hourly_summary(store, _event_time(event))
    return {  # plain JSON types only; Decimal is not JSON serializable
        "windowStart": summary["timestamp"],
        "windowEnd": summary["windowEnd"],
        "eventCount": summary["eventCount"],
    }
