"""Transport-neutral memory-kernel assembly used by the competition adapter.

``server`` builds one configured kernel and ``handler`` maps JSON-friendly verbs
to the public MemoryAPI. ``profiles`` provides layer stacking, while
``config_loader`` reads YAML/JSON layers and expands environment placeholders.
"""
