"""Backward-compatibility pointer to src.rag.ingestion_registry."""

import sys

from src.rag import ingestion_registry

sys.modules[__name__] = ingestion_registry
