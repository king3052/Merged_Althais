"""opsintel: the operational intelligence platform core (docs/OPS_PLATFORM.md).

Connect (connectors.py) -> understand (ingest.py, graph.py) -> discover (discovery.py) -> estimate (roi.py).
Industries plug in as adapters (adapters/); the core never imports one directly (registry.py looks them up by name).
"""
