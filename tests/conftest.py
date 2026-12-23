import pytest

from coldchain_agent.agent import DataAgent, demo_agent
from coldchain_agent.data import build_database
from coldchain_agent.metadata.review import load_catalog
from coldchain_agent.semantic.model import load_model


@pytest.fixture(scope="session")
def con():
    return build_database()


@pytest.fixture(scope="session")
def model():
    return load_model()


@pytest.fixture(scope="session")
def catalog():
    return load_catalog()


@pytest.fixture
def agent() -> DataAgent:
    return demo_agent(b"test-key" * 4)
