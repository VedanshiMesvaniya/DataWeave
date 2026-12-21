"""Backward-compatibility pointer to src.sql.schema_sync."""

import sys

from src.sql import schema_sync

sys.modules[__name__] = schema_sync
