"""Backward-compatibility pointer to src.rag.ingestion."""

import sys

from src.rag import ingestion

sys.modules[__name__] = ingestion
