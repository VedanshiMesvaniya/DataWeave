"""Backward-compatibility pointer to src.sql.grounding.values."""

import sys

from src.sql.grounding import values

sys.modules[__name__] = values
