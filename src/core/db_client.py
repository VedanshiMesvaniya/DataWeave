"""Backward-compatibility pointer to src.sql.executor."""

import sys

from src.sql import executor

sys.modules[__name__] = executor
