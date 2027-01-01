from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "learnharness_data"


@pytest.fixture
def lh_data_dir() -> Path:
    return FIXTURES


@pytest.fixture
def state_path(tmp_path: Path) -> Path:
    return tmp_path / "srs_state.json"
