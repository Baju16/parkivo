from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

from app.main import ROUTING_KEY, create_app
from app.messaging import InMemoryEventBroker
from tests.fakes import FakeEurekaClient

BODY = {"space_id": 1, "user_id": "jan"}


def http_error(code):
    return HTTPError("http://parking/spaces/1", code, "error", {}, None)


def test_created_reservation_publishes_event(client, broker):
    response = client.post("/reservations", json=BODY)
    assert response.status_code == 201

    assert len(broker.published) == 1
    routing_key, event = broker.published[0]
    assert routing_key == ROUTING_KEY == "reservation.created"
    assert event["event_type"] == "ReservationCreated"
    assert event["event_id"].startswith("evt-")
    assert event["reservation_id"] == response.json()["id"]
    assert event["space_id"] == 1
    assert event["user_id"] == "jan"
    assert event["occurred_at"].endswith("+00:00")


def test_each_reservation_gets_its_own_event_id(client, broker):
    client.post("/reservations", json=BODY)
    client.post("/reservations", json={"space_id": 2, "user_id": "ola"})
    ids = [event["event_id"] for _, event in broker.published]
    assert len(ids) == 2 and ids[0] != ids[1]


@pytest.mark.parametrize(
    "fake, body, expected",
    [
        (FakeEurekaClient(error=http_error(404)), BODY, 404),
        (FakeEurekaClient(response={"id": 1, "status": "OCCUPIED"}), BODY, 409),
        (FakeEurekaClient(), {"space_id": 1}, 422),
    ],
)
def test_rejected_request_publishes_nothing(fake, body, expected):
    broker = InMemoryEventBroker()
    with TestClient(create_app(eureka_client=fake, event_broker=broker)) as client:
        assert client.post("/reservations", json=body).status_code == expected
        assert broker.published == []
        assert client.get("/reservations").json() == []


def test_broker_down_is_503_and_reservation_not_kept():
    broker = InMemoryEventBroker(down=True)
    with TestClient(create_app(eureka_client=FakeEurekaClient(), event_broker=broker)) as client:
        response = client.post("/reservations", json=BODY)
        assert response.status_code == 503
        assert response.json() == {"detail": "Message broker is unavailable"}
        assert broker.published == []
        assert client.get("/reservations").json() == []
