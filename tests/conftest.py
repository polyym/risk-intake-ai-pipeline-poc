"""Shared test fixtures for the Risk Intake AI Pipeline test suite."""

import json
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def logger(mocker):
    """A mock logger that captures all calls without writing to disk."""
    return mocker.MagicMock()


@pytest.fixture
def mock_responses():
    """Load canned AI responses from the fixtures directory."""
    with open(FIXTURES_DIR / "mock_ai_responses.json", encoding="utf-8") as f:
        return json.load(f)
