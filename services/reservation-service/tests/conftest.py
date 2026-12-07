import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.messaging import InMemoryEventBroker
from tests.fakes import FakeEurekaClient


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    # każdy test ma własną bazę SQLite, także gdy wywołuje create_app() bez argumentów
    url = "sqlite:///" + (tmp_path / "reservations.db").as_posix()
    monkeypatch.setenv("DATABASE_URL", url)
    return url


@pytest.fixture
def fake():
    return FakeEurekaClient()


@pytest.fixture
def broker():
    return InMemoryEventBroker()


@pytest.fixture
def client(fake, broker):
    # Atrapa zamiast Eureki: testy nie łączą się z rejestrem ani z Parking Service.
    with TestClient(create_app(eureka_client=fake, event_broker=broker)) as test_client:
        yield test_client
