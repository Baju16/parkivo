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


@pytest.fixture(autouse=True)
def no_real_rabbitmq(monkeypatch):
    # testy, które nie przekazują brokera, dostają atrapę zamiast prawdziwego RabbitMQ
    monkeypatch.setattr("app.main.RabbitEventBroker", InMemoryEventBroker)


@pytest.fixture
def broker():
    return InMemoryEventBroker()


@pytest.fixture
def fake_redis():
    return MemoryRedis()


@pytest.fixture
def client(tmp_path, monkeypatch, fake_redis, broker):
    # Osobna baza w tmp_path i osobny cache dla każdego testu.
    monkeypatch.setenv("CACHE_PREFIX", "lab2:test:parking-service")
    db_url = "sqlite:///" + (tmp_path / "test.db").as_posix()
    with TestClient(create_app(database_url=db_url, redis_client=fake_redis, eureka_client=FakeEurekaClient(), event_broker=broker)) as test_client:
        yield test_client
