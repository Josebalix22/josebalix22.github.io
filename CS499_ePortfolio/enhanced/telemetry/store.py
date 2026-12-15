"""
store.py: telemetry persistence (CS 499, Category Three: Databases).

Data model (one DynamoDB table, designed from the access patterns first):

  Access pattern                                   Served by
  -----------------------------------------------  -----------------------------------------
  A. One device's readings for a time range        table: deviceId (HASH) + timestamp (RANGE)
  B. All devices, one category, one time window    GSI "category-created-index":
                                                   categorySlug (HASH) + created_at (RANGE)
  C. Hourly summary records                        table: deviceId="SUMMARY#HOURLY" + timestamp

Items written by the analytics job carry no categorySlug, so they never appear
in the GSI (a sparse index): analytics reads cannot see their own output.

The boto3 table object is injected, which keeps this module importable and
testable without AWS credentials or the boto3 package.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional

from .interface import (
    DuplicateEventError,
    TelemetryStorageError,
    TelemetryStore,
)
from .validation import require_device_id, require_timestamp, validate_event

CATEGORY_HEATING = "heating"
CATEGORY_IDLE = "idle"
CATEGORIES = (CATEGORY_HEATING, CATEGORY_IDLE)
CATEGORY_INDEX = "category-created-index"
SUMMARY_PREFIX = "SUMMARY#"


def utc_timestamp(moment: Optional[datetime] = None) -> str:
    """Format a moment as 2026-12-11T22:24:00.123Z (UTC, fixed millisecond width)."""
    moment = (moment or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def category_for(event: Dict[str, Any]) -> str:
    return CATEGORY_HEATING if event["heatOn"] else CATEGORY_IDLE


def to_item(event: Dict[str, Any], created_at: str) -> Dict[str, Any]:
    """Build the stored record from a *validated* event.

    Fields are copied one by one, never with **event, so nothing the caller adds
    can reach the table even if validation were loosened later.
    DynamoDB cannot store Python floats, so numbers become Decimal via str()
    (Decimal(float) would store binary rounding noise such as 68.099999...).
    """
    return {
        "deviceId": event["deviceId"],
        "timestamp": event["timestamp"],
        "currentTemp": Decimal(str(event["currentTemp"])),
        "setPoint": Decimal(str(event["setPoint"])),
        "heatOn": event["heatOn"],
        "elapsed": event["elapsed"],
        "categorySlug": category_for(event),
        "created_at": created_at,
    }


def _error_code(exc: BaseException) -> str:
    """Pull the AWS error code out of a botocore ClientError without importing botocore."""
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        return str(response.get("Error", {}).get("Code", ""))
    return ""


class InMemoryTelemetryStore(TelemetryStore):
    """Same contract as the DynamoDB store, kept in a dict. For tests and offline development."""

    def __init__(self, clock: Callable[[], str] = utc_timestamp):
        self._clock = clock
        self.items: Dict[tuple, Dict[str, Any]] = {}

    def store(self, event: Dict[str, Any]) -> Dict[str, Any]:
        validate_event(event)
        key = (event["deviceId"], event["timestamp"])
        if key in self.items:
            raise DuplicateEventError("an event with this deviceId and timestamp already exists")
        item = to_item(event, self._clock())
        self.items[key] = item
        return dict(item)


class DynamoTelemetryStore(TelemetryStore):
    """DynamoDB-backed store. `table` is a boto3 `Table` resource (or anything shaped like one)."""

    def __init__(self, table: Any, clock: Callable[[], str] = utc_timestamp):
        self._table = table
        self._clock = clock

    @classmethod
    def from_table_name(cls, table_name: str, region_name: Optional[str] = None) -> "DynamoTelemetryStore":
        import boto3  # imported here so tests and the controller never need it

        resource = boto3.resource("dynamodb", region_name=region_name)
        return cls(resource.Table(table_name))

    # ------------------------------------------------------------------ writes

    def store(self, event: Dict[str, Any]) -> Dict[str, Any]:
        validate_event(event)  # nothing reaches the network unless this passes
        item = to_item(event, self._clock())
        try:
            # Refuse to overwrite: a replayed or duplicated event must not silently replace data.
            self._table.put_item(Item=item, ConditionExpression="attribute_not_exists(deviceId)")
        except Exception as exc:
            if _error_code(exc) == "ConditionalCheckFailedException":
                raise DuplicateEventError(
                    "an event with this deviceId and timestamp already exists"
                ) from exc
            # Deliberately generic: no table names, ARNs, or request details in the message.
            raise TelemetryStorageError("telemetry write failed") from exc
        return item

    def put_summary(self, summary: Dict[str, Any]) -> None:
        """Write (or idempotently overwrite) one summary record. Used by the analytics job."""
        if not str(summary.get("deviceId", "")).startswith(SUMMARY_PREFIX):
            raise ValueError("summary records must use a SUMMARY# deviceId")
        try:
            self._table.put_item(Item=summary)
        except Exception as exc:
            raise TelemetryStorageError("summary write failed") from exc

    # ------------------------------------------------------------------- reads

    def query_device(self, device_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        """Access pattern A: one device, inclusive time range, oldest first."""
        require_device_id(device_id)
        require_timestamp(start, "start")
        require_timestamp(end, "end")
        return self._query(
            KeyConditionExpression="deviceId = :d AND #ts BETWEEN :s AND :e",
            ExpressionAttributeNames={"#ts": "timestamp"},  # "timestamp" is a DynamoDB reserved word
            ExpressionAttributeValues={":d": device_id, ":s": start, ":e": end},
        )

    def query_category(self, category: str, start: str, end: str) -> List[Dict[str, Any]]:
        """Access pattern B: every device, one category, inclusive window on created_at."""
        if category not in CATEGORIES:
            raise ValueError(f"category must be one of {CATEGORIES}")
        require_timestamp(start, "start")
        require_timestamp(end, "end")
        return self._query(
            IndexName=CATEGORY_INDEX,
            KeyConditionExpression="categorySlug = :c AND created_at BETWEEN :s AND :e",
            ExpressionAttributeValues={":c": category, ":s": start, ":e": end},
        )

    def _query(self, **kwargs: Any) -> List[Dict[str, Any]]:
        """Run a query to completion, following pagination (a response holds at most 1 MB).

        All caller-supplied values travel as ExpressionAttributeValues, never
        spliced into the expression string, so there is nothing to inject into.
        """
        items: List[Dict[str, Any]] = []
        while True:
            try:
                response = self._table.query(**kwargs)
            except Exception as exc:
                raise TelemetryStorageError("telemetry query failed") from exc
            items.extend(response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                return items
            kwargs["ExclusiveStartKey"] = last_key
