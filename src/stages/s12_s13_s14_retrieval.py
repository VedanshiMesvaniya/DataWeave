"""Backward-compatibility pointer to src.rag.retrieval."""

import sys

from src.rag import retrieval

sys.modules[__name__] = retrieval
