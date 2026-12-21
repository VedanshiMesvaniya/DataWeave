"""Backward-compatibility pointer to src.sql.safety.drift."""

import sys

from src.sql.safety import drift

if __name__ == "__main__":
    drift.main()
else:
    sys.modules[__name__] = drift
