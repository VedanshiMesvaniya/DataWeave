"""Backward-compatibility pointer to src.rag.metadata_store."""

import sys

from src.rag import metadata_store

sys.modules[__name__] = metadata_store
