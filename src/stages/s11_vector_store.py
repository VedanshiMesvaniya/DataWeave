"""Backward-compatibility pointer to src.rag.stages.s11_vector_store."""

import sys

from src.rag.stages import s11_vector_store

sys.modules[__name__] = s11_vector_store
