"""Integration tests: the Category One controller publishing to the Category Three store."""
import re

import pytest

from controller import ThermostatController
from fakes import FakeTable
from heater import Heater
from scheduler import Scheduler
from sensor import TemperatureSensor
from telemetry.interface import TelemetryStorageError, TelemetryStore
from telemetry.store import DynamoTelemetryStore, InMemoryTelemetryStore

TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")


@pytest.fixture
def parts(tmp_path):
    schedule = tmp_path / "schedule.json"
    schedule.write_text('{"default": 70.0}', encoding="utf-8")
    return (TemperatureSensor(simulation_mode=True, base_temp=60.0),
            Heater(simulation_mode=True),
            Scheduler(schedule_path=str(schedule)))


def make_controller(parts, store=None, **kwargs):
    sensor, heater, scheduler = parts
    return ThermostatController(sensor, heater, scheduler, telemetry_store=store, **kwargs)


def test_controller_without_a_store_behaves_exactly_as_before(parts):
    controller = make_controller(parts)
    state = controller.tick()
    assert state.heat_on is True and controller.telemetry_errors == 0


def test_each_tick_publishes_one_valid_record(parts):
    store = InMemoryTelemetryStore()
    controller = make_controller(parts, store, device_id="kitchen-1")
    # two ticks in the same millisecond would collide on the key, so force distinct instants
    for _ in range(3):
        controller.tick()
        import time; time.sleep(0.002)
    assert len(store.items) == 3
    for (device, timestamp), item in store.items.items():
        assert device == "kitchen-1" and TIMESTAMP.fullmatch(timestamp)
        assert item["categorySlug"] == "heating"          # 60 F is below the 70 F set-point


def test_state_to_telemetry_produces_a_valid_event(parts):
    from telemetry.validation import validate_event
    state = make_controller(parts).tick()
    validate_event(state.to_telemetry("thermostat-001"))


class BrokenStore(TelemetryStore):
    def store(self, event):
        raise TelemetryStorageError("database unreachable")


def test_a_storage_outage_does_not_stop_the_heater(parts):
    controller = make_controller(parts, BrokenStore())
    states = [controller.tick() for _ in range(5)]
    assert all(s.heat_on for s in states)                 # control decisions unaffected
    assert controller.elapsed == 5
    assert controller.telemetry_errors == 5


def test_an_invalid_device_id_is_counted_not_raised(parts):
    controller = make_controller(parts, InMemoryTelemetryStore(), device_id="bad id!")
    controller.tick()
    assert controller.telemetry_errors == 1


def test_programming_errors_still_surface(parts):
    class Buggy(TelemetryStore):
        def store(self, event):
            raise KeyError("a real bug")
    with pytest.raises(KeyError):
        make_controller(parts, Buggy()).tick()


def test_controller_to_dynamo_store_end_to_end_with_a_fake_table(parts):
    table = FakeTable()
    controller = make_controller(parts, DynamoTelemetryStore(table))
    controller.tick()
    assert len(table.items) == 1
    (_, condition), = table.put_calls
    assert condition == "attribute_not_exists(deviceId)"
