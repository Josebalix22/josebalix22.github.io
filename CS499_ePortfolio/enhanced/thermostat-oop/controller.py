"""
controller.py — Thermostat OOP Port (Category 1: Software Design & Engineering)
CS 499 ePortfolio Enhancement

ThermostatController ties together Sensor, Heater, and Scheduler into
the main state machine that mirrors the original Raspberry Pi project's
control loop, now expressed as a clean, testable class.

Category 3 (Databases) change: the controller can optionally publish each
control cycle to a TelemetryStore. The store is injected, exactly like the
sensor and heater, so the controller does not know or care whether records
go to DynamoDB or to memory. A telemetry failure never stops the control loop.
"""

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sensor import TemperatureSensor
from heater import Heater
from scheduler import Scheduler
from telemetry.interface import TelemetryError, TelemetryStore

logger = logging.getLogger(__name__)


class ThermostatState:
    """Immutable snapshot of the thermostat at one point in time."""
    __slots__ = ("timestamp", "recorded_at", "current_temp", "set_point", "heat_on", "elapsed")

    def __init__(self, current_temp: float, set_point: float,
                 heat_on: bool, elapsed: int):
        self.timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.recorded_at = datetime.now(timezone.utc)  # for telemetry: unambiguous UTC
        self.current_temp = current_temp
        self.set_point = set_point
        self.heat_on = heat_on
        self.elapsed = elapsed

    def to_telemetry(self, device_id: str) -> Dict[str, Any]:
        """Build the event dict the telemetry layer validates and stores."""
        moment = self.recorded_at
        return {
            "deviceId": device_id,
            "timestamp": moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z",
            "currentTemp": self.current_temp,
            "setPoint": self.set_point,
            "heatOn": self.heat_on,
            "elapsed": self.elapsed,
        }

    def to_uart(self) -> str:
        """Format a UART-style log line matching the original project output."""
        status = "ON " if self.heat_on else "OFF"
        return (
            f"[{self.timestamp}] "
            f"Temp={self.current_temp:.1f}F  "
            f"SetPoint={self.set_point:.1f}F  "
            f"Heat={status}  "
            f"Elapsed={self.elapsed}s"
        )


class ThermostatController:
    """
    Main state machine for the thermostat.

    Orchestrates Sensor → decision logic → Heater output, and logs
    each cycle in UART format.  The 1-second tick matches the hardware
    timer interval from the original embedded project.
    """

    def __init__(
        self,
        sensor: TemperatureSensor,
        heater: Heater,
        scheduler: Scheduler,
        tick_interval: float = 1.0,
        telemetry_store: Optional[TelemetryStore] = None,
        device_id: str = "thermostat-001",
    ):
        self._sensor = sensor
        self._heater = heater
        self._scheduler = scheduler
        self._tick_interval = tick_interval
        self._elapsed: int = 0
        self._running: bool = False
        self._last_state: Optional[ThermostatState] = None
        self._telemetry_store = telemetry_store
        self._device_id = device_id
        self._telemetry_errors: int = 0

    def tick(self, at: datetime = None) -> ThermostatState:
        """
        Execute one control cycle.

        Reads the sensor, gets the active set-point, updates the
        heater, and returns the current state snapshot.
        """
        current_temp = self._sensor.read()
        set_point = self._scheduler.get_setpoint(at)

        # State machine: heat ON when temp is below set-point
        heat_on = current_temp < set_point
        self._heater.set(heat_on)
        self._elapsed += 1

        state = ThermostatState(current_temp, set_point, heat_on, self._elapsed)
        self._last_state = state
        if self._telemetry_store is not None:
            self._publish(state)
        return state

    def _publish(self, state: ThermostatState) -> None:
        """Send one sample to the telemetry store; never let a failure escape.

        Heating must keep working when the network or the database is down, so
        TelemetryError is counted and logged, not raised. Any other exception is
        a bug and is allowed to surface.
        """
        try:
            self._telemetry_store.store(state.to_telemetry(self._device_id))
        except TelemetryError as exc:
            self._telemetry_errors += 1
            logger.warning("telemetry not stored (%d so far): %s", self._telemetry_errors, str(exc)[:200])

    def run(self, cycles: int = None) -> None:
        """
        Run the control loop.

        Args:
            cycles: Number of ticks before stopping.  None = run until
                    interrupted with Ctrl-C.
        """
        self._running = True
        count = 0
        print("Thermostat started. Press Ctrl-C to stop.")
        try:
            while self._running:
                state = self.tick()
                print(state.to_uart())
                count += 1
                if cycles is not None and count >= cycles:
                    break
                time.sleep(self._tick_interval)
        except KeyboardInterrupt:
            pass
        finally:
            self._heater.turn_off()
            print("Thermostat stopped.")

    def stop(self) -> None:
        self._running = False

    @property
    def last_state(self) -> Optional[ThermostatState]:
        return self._last_state

    @property
    def elapsed(self) -> int:
        return self._elapsed

    @property
    def telemetry_errors(self) -> int:
        """Number of samples that could not be stored since start-up."""
        return self._telemetry_errors


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Raspberry Pi Thermostat Simulation")
    parser.add_argument("--schedule", default="schedule.json",
                        help="Path to weekly schedule JSON file")
    parser.add_argument("--temp", type=float, default=68.0,
                        help="Simulated starting temperature (°F)")
    parser.add_argument("--cycles", type=int, default=None,
                        help="Number of cycles to run (default: infinite)")
    parser.add_argument("--store", choices=("none", "dynamo"), default="none",
                        help="Where to send telemetry (default: nowhere)")
    parser.add_argument("--table", default="ThermostatTelemetry",
                        help="DynamoDB table name (used with --store dynamo)")
    parser.add_argument("--device-id", default="thermostat-001",
                        help="Letters, digits, '_' and '-' only")
    args = parser.parse_args()

    store = None
    if args.store == "dynamo":
        from telemetry.store import DynamoTelemetryStore
        store = DynamoTelemetryStore.from_table_name(args.table)

    sensor = TemperatureSensor(simulation_mode=True, base_temp=args.temp)
    heater = Heater(simulation_mode=True)
    scheduler = Scheduler(schedule_path=args.schedule)
    ctrl = ThermostatController(sensor, heater, scheduler,
                                telemetry_store=store, device_id=args.device_id)
    ctrl.run(cycles=args.cycles)
