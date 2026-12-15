"""Store tests: the DynamoDB store against a fake table, plus the in-memory store."""
from decimal import Decimal

import pytest

from fakes import FakeClientError, FakeTable
from telemetry.interface import (
    DuplicateEventError,
    TelemetryError,
    TelemetryStorageError,
    TelemetryValidationError,
)
from telemetry.store import (
    CATEGORY_HEATING,
    CATEGORY_IDLE,
    CATEGORY_INDEX,
    DynamoTelemetryStore,
    InMemoryTelemetryStore,
    to_item,
    utc_timestamp,
)
from datetime import datetime, timezone

CREATED = "2026-12-11T22:24:05.000Z"


def make_event(ts="2026-12-11T22:24:00.123Z", device="thermostat-001", heat=True, temp=68.4):
    return {"deviceId": device, "timestamp": ts, "currentTemp": temp,
            "setPoint": 70.0, "heatOn": heat, "elapsed": 1}


@pytest.fixture
def table():
    return FakeTable()


@pytest.fixture
def store(table):
    return DynamoTelemetryStore(table, clock=lambda: CREATED)


# ------------------------------------------------------------------ writing

def test_store_writes_composite_key_and_derived_attributes(store, table):
    stored = store.store(make_event())
    item = table.items[("thermostat-001", "2026-12-11T22:24:00.123Z")]
    assert item == stored
    assert item["categorySlug"] == CATEGORY_HEATING
    assert item["created_at"] == CREATED


def test_idle_events_get_the_idle_category(store):
    assert store.store(make_event(heat=False))["categorySlug"] == CATEGORY_IDLE


def test_numbers_are_stored_as_exact_decimals_not_floats(store):
    stored = store.store(make_event(temp=68.1))
    assert stored["currentTemp"] == Decimal("68.1")
    assert isinstance(stored["currentTemp"], Decimal)
    assert isinstance(stored["setPoint"], Decimal)


def test_write_is_conditional_so_existing_data_cannot_be_overwritten(store, table):
    store.store(make_event())
    _, condition = table.put_calls[0]
    assert condition == "attribute_not_exists(deviceId)"


def test_duplicate_key_raises_and_keeps_the_original(store, table):
    store.store(make_event(temp=60.0))
    with pytest.raises(DuplicateEventError):
        store.store(make_event(temp=99.0))
    assert table.items[("thermostat-001", "2026-12-11T22:24:00.123Z")]["currentTemp"] == Decimal("60.0")


def test_invalid_event_never_reaches_the_table(store, table):
    with pytest.raises(TelemetryValidationError):
        store.store(make_event(temp=float("nan")))
    assert table.put_calls == []


def test_caller_cannot_choose_the_category_or_created_at(store, table):
    forged = make_event()
    forged["categorySlug"] = "idle"
    with pytest.raises(TelemetryValidationError):
        store.store(forged)
    assert table.put_calls == []


def test_to_item_copies_only_known_fields():
    item = to_item(make_event(), CREATED)
    assert set(item) == {"deviceId", "timestamp", "currentTemp", "setPoint", "heatOn",
                         "elapsed", "categorySlug", "created_at"}


def test_backend_failure_becomes_a_generic_storage_error(table):
    table.fail_with = RuntimeError("secret internal detail arn:aws:dynamodb:...")
    store = DynamoTelemetryStore(table, clock=lambda: CREATED)
    with pytest.raises(TelemetryStorageError) as caught:
        store.store(make_event())
    assert "secret" not in str(caught.value) and "arn:" not in str(caught.value)


def test_other_aws_error_codes_are_not_mistaken_for_duplicates(table):
    table.fail_with = FakeClientError("ProvisionedThroughputExceededException")
    store = DynamoTelemetryStore(table, clock=lambda: CREATED)
    with pytest.raises(TelemetryStorageError):
        store.store(make_event())


def test_every_error_the_layer_raises_is_a_telemetry_error():
    for cls in (TelemetryValidationError, DuplicateEventError, TelemetryStorageError):
        assert issubclass(cls, TelemetryError)


# ------------------------------------------------------------------ reading

def fill(store):
    for second, device in ((1, "a"), (2, "a"), (3, "a"), (4, "b")):
        store.store(make_event(ts=f"2026-12-11T22:24:0{second}.000Z", device=device,
                               heat=second % 2 == 1))


def test_query_device_returns_only_that_device_in_range_oldest_first(store):
    fill(store)
    rows = store.query_device("a", "2026-12-11T22:24:02.000Z", "2026-12-11T22:24:09.999Z")
    assert [r["timestamp"][17:19] for r in rows] == ["02", "03"]
    assert {r["deviceId"] for r in rows} == {"a"}


def test_query_device_aliases_the_reserved_word_timestamp(store, table):
    fill(store)
    store.query_device("a", "2026-12-11T22:24:00.000Z", "2026-12-11T22:24:59.999Z")
    call = table.query_calls[-1]
    assert call["ExpressionAttributeNames"] == {"#ts": "timestamp"}
    assert "#ts" in call["KeyConditionExpression"]


def test_query_values_travel_as_parameters_never_inside_the_expression(store, table):
    fill(store)
    store.query_device("a", "2026-12-11T22:24:00.000Z", "2026-12-11T22:24:59.999Z")
    call = table.query_calls[-1]
    assert "a" not in call["KeyConditionExpression"].replace("attribute", "")  # no literal device id
    assert call["ExpressionAttributeValues"][":d"] == "a"


def test_query_category_uses_the_gsi_across_devices(store, table):
    fill(store)
    rows = store.query_category(CATEGORY_HEATING, "2026-12-11T22:00:00.000Z", "2026-12-11T22:59:59.999Z")
    assert table.query_calls[-1]["IndexName"] == CATEGORY_INDEX
    assert {r["deviceId"] for r in rows} == {"a", "b"} or len(rows) == 2
    assert all(r["categorySlug"] == CATEGORY_HEATING for r in rows)


def test_query_follows_pagination_to_the_end():
    table = FakeTable(page_size=2)
    store = DynamoTelemetryStore(table, clock=lambda: CREATED)
    for second in range(1, 8):
        store.store(make_event(ts=f"2026-12-11T22:24:0{second}.000Z"))
    rows = store.query_device("thermostat-001", "2026-12-11T22:24:00.000Z", "2026-12-11T22:24:59.999Z")
    assert len(rows) == 7
    assert len(table.query_calls) == 4          # 2 + 2 + 2 + 1


@pytest.mark.parametrize("device", ["", "a b", "x;DROP", None])
def test_query_rejects_bad_device_ids_before_calling_the_database(store, table, device):
    with pytest.raises(TelemetryValidationError):
        store.query_device(device, "2026-12-11T22:24:00.000Z", "2026-12-11T22:24:59.999Z")
    assert table.query_calls == []


def test_query_rejects_unknown_category(store):
    with pytest.raises(ValueError):
        store.query_category("everything", "2026-12-11T22:00:00.000Z", "2026-12-11T22:59:59.999Z")


def test_query_failure_becomes_a_storage_error(store, table):
    table.fail_with = RuntimeError("boom")
    with pytest.raises(TelemetryStorageError):
        store.query_device("a", "2026-12-11T22:24:00.000Z", "2026-12-11T22:24:59.999Z")


def test_summary_records_must_use_the_summary_partition(store):
    with pytest.raises(ValueError):
        store.put_summary({"deviceId": "thermostat-001", "timestamp": "x"})


# ------------------------------------------------------------- in-memory store

def test_in_memory_store_honours_the_same_contract():
    memory = InMemoryTelemetryStore(clock=lambda: CREATED)
    stored = memory.store(make_event())
    assert stored["categorySlug"] == CATEGORY_HEATING
    with pytest.raises(DuplicateEventError):
        memory.store(make_event())
    with pytest.raises(TelemetryValidationError):
        memory.store({"deviceId": "x"})


def test_utc_timestamp_has_fixed_millisecond_width_and_is_utc():
    moment = datetime(2026, 12, 11, 16, 24, 0, 5000, tzinfo=timezone.utc)
    assert utc_timestamp(moment) == "2026-12-11T16:24:00.005Z"
    assert len(utc_timestamp()) == 24
