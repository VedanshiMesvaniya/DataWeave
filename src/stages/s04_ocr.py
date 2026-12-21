"""Backward-compatibility pointer to src.rag.stages.s04_ocr."""

import sys

from src.rag.stages import s04_ocr

sys.modules[__name__] = s04_ocr
