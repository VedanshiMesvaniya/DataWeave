"""Backward-compatibility pointer to src.sql.safety.columns."""

import sys

from src.sql.safety import columns

sys.modules[__name__] = columns
