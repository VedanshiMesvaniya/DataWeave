"""Backward-compatibility pointer to src.rag.stages.s02_classification."""

import sys

from src.rag.stages import s02_classification

sys.modules[__name__] = s02_classification
