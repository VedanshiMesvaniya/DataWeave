"""Backward-compatibility pointer to src.rag.stages.s10_embeddings."""

import sys

from src.rag.stages import s10_embeddings

sys.modules[__name__] = s10_embeddings
