"""Backward-compatibility pointer to src.rag.stages.s06_tables."""

import sys

from src.rag.stages import s06_tables

sys.modules[__name__] = s06_tables
