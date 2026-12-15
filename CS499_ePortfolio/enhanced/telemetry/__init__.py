"""Telemetry persistence layer for the thermostat (CS 499, Category Three: Databases).

Deliberately import-free so that `import telemetry` never pulls in boto3 or
jsonschema; each submodule imports only what it needs.
"""
