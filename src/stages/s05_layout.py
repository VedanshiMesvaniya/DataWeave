"""Backward-compatibility pointer to src.rag.stages.s05_layout."""

import sys

from src.rag.stages import s05_layout

sys.modules[__name__] = s05_layout
