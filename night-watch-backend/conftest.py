import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import pytest

import integration
from state import registry


@pytest.fixture(autouse=True)
def _mock_engine_and_clean_state():
    integration.use_mock()
    registry.sessions.clear()
    yield
    registry.clear()
    integration.use_mock()
