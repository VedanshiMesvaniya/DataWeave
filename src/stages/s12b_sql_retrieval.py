"""Backward-compatibility pointer to src.sql.retriever."""

import sys

from src.sql import retriever

sys.modules[__name__] = retriever
