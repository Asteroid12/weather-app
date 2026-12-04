import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


@pytest.fixture
def fixture():
    """Load a saved real API response by file name."""
    def load(name):
        return json.loads((FIXTURES / name).read_text())
    return load
