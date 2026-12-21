"""Backward-compatibility pointer to src.rag.folder_ingestion."""

import sys

from src.rag import folder_ingestion

sys.modules[__name__] = folder_ingestion
