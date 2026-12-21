"""Backward-compatibility pointer to src.rag.stages.s01_file_detection."""

import sys

from src.rag.stages import s01_file_detection

sys.modules[__name__] = s01_file_detection
