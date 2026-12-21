"""Shared pytest fixtures for test isolation."""

from __future__ import annotations

import pytest

from src.core.query_cache import get_shared_retrieval_cache
from src.stages.s12b_sql_retrieval import SQLRetriever


@pytest.fixture(autouse=True)
def _clear_shared_caches():
    """Prevent process-wide caches from leaking state between tests."""
    SQLRetriever.clear_result_cache()
    get_shared_retrieval_cache().invalidate_all()
    yield
    SQLRetriever.clear_result_cache()
    get_shared_retrieval_cache().invalidate_all()
