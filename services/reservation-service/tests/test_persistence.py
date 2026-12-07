from fastapi.testclient import TestClient

from app.main import create_app
from app.messaging import InMemoryEventBroker
from tests.fakes import FakeEurekaClient


def make_client(database_url):
    app = create_app(
        eureka_client=FakeEurekaClient(),
        event_broker=InMemoryEventBroker(),
        database_url=database_url,
    )
    return TestClient(app)


def test_reservation_survives_application_restart(isolated_database):
    with make_client(isolated_database) as client:
        created = client.post("/reservations", json={"space_id": 1, "user_id": "jan"})
        assert created.status_code == 201

    # nowa instancja aplikacji na tej samej bazie = restart procesu
    with make_client(isolated_database) as client:
        fetched = client.get(f"/reservations/{created.json()['id']}")
        assert fetched.status_code == 200
        assert fetched.json() == created.json()
        assert client.get("/reservations").json() == [created.json()]


def test_ids_continue_after_restart(isolated_database):
    with make_client(isolated_database) as client:
        first = client.post("/reservations", json={"space_id": 1, "user_id": "jan"}).json()
    with make_client(isolated_database) as client:
        second = client.post("/reservations", json={"space_id": 2, "user_id": "ola"}).json()
    assert second["id"] == first["id"] + 1


def test_rollback_after_broker_failure_is_persistent(isolated_database):
    app = create_app(
        eureka_client=FakeEurekaClient(),
        event_broker=InMemoryEventBroker(down=True),
        database_url=isolated_database,
    )
    with TestClient(app) as client:
        assert client.post("/reservations", json={"space_id": 1, "user_id": "jan"}).status_code == 503
    with make_client(isolated_database) as client:
        assert client.get("/reservations").json() == []
