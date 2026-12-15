"""Make the thermostat-oop modules and the telemetry package importable.

Run from the `enhanced` folder:   python -m pytest tests -v
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENHANCED = os.path.dirname(HERE)
for path in (ENHANCED, os.path.join(ENHANCED, "thermostat-oop"), HERE):
    if path not in sys.path:
        sys.path.insert(0, path)
