"""Backward-compatibility pointer to src.rag.stages.s03_parsing."""

import sys

from src.rag.stages import s03_parsing

sys.modules[__name__] = s03_parsing
