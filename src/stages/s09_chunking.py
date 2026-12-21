"""Backward-compatibility pointer to src.rag.stages.s09_chunking."""

import sys

from src.rag.stages import s09_chunking

sys.modules[__name__] = s09_chunking
