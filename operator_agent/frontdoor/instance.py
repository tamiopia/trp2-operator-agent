"""One id per running process, kept in its own cheap module.

The relay worker needs this id for its first request, before the engine is imported. Contract answers
carry the same id, so a test bed can see when two agent processes answer one relay (each with its own
memory), which breaks every exactly-once rule.
"""
from __future__ import annotations

import uuid

INSTANCE_ID = uuid.uuid4().hex[:12]
