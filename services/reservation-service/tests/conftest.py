import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError

from app.main import create_app
from app.messaging import InMemoryEventBroker
from tests.fakes import FakeEurekaClient


class MemoryRedis:
    """Zamiennik Redis do testów (bez TTL); nie zastępuje ręcznej próby na prawdziwym Redis."""

    def __init__(self):
        self.values = {}
        self.expirations = {}
        self.down = False

    def check(self):
        if self.down:
            raise ConnectionError("Simulated outage")

    def get(self, key):
        self.check()
        return self.values.get(key)

    def set(self, key, value, ex):
        self.check()
        self.values[key] = value
        self.expirations[key] = ex

    def delete(self, key):
        self.check()
        self.values.pop(key, None)
        self.expirations.pop(key, None)

    def ping(self):
        self.check()
        return True

    def close(self):
        pass


@pytest.fixture
def fake_redis():
    return MemoryRedis()


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch, fake_redis):
    # żaden test nie łączy się z prawdziwym Redisem, także gdy nie przekazuje redis_client
    monkeypatch.setenv("CACHE_PREFIX", "test:reservation-service")
    monkeypatch.setattr("app.main.make_redis", lambda url: fake_redis)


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
