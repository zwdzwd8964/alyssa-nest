"""Test setup: force all storage into a throwaway temp directory before ``nest``
is imported, so tests never touch Alyssa's real data."""
import os
import tempfile

os.environ.setdefault("NEST_DATA_DIR", tempfile.mkdtemp(prefix="nest_test_"))

import pytest  # noqa: E402

from nest import config  # noqa: E402
from nest.repository import Repository  # noqa: E402


@pytest.fixture
def repo():
    """A Repository backed by a fresh, empty database for each test."""
    if config.DB_PATH.exists():
        config.DB_PATH.unlink()
    return Repository()
