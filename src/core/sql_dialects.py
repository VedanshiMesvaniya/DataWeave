"""Backward-compatibility pointer to src.sql.dialects."""

import sys

from src.sql import dialects

sys.modules[__name__] = dialects
