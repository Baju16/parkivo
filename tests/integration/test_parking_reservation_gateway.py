import os
from uuid import uuid4

import httpx
import pytest


@pytest.fixture
def gateway():
    url = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
    with httpx.Client(base_url=url, timeout=10, trust_env=False) as client:
        yield client


@pytest.fixture
def free_space(gateway):
    # Każdy test dostaje własny parking i miejsce o unikalnych nazwach,
    # więc nie zależy od danych z wcześniejszych uruchomień.
    suffix = uuid4().hex[:8]
    lot = gateway.post(
        "/api/parking-lots",
        json={"name": f"LAB4-{suffix}", "address": "ul. Testowa 1"},
    )
    assert lot.status_code == 201, lot.text
    lot_id = lot.json()["id"]

    space = gateway.post(
        f"/api/parking-lots/{lot_id}/spaces", json={"number": f"T-{suffix[:6]}"}
    )
    assert space.status_code == 201, space.text
    return space.json()


def set_status(gateway, space_id, status):
    return gateway.patch(f"/api/spaces/{space_id}/status", json={"status": status})


def test_read_space_through_gateway_is_cached(gateway, free_space):
    path = f"/api/spaces/{free_space['id']}"
    for expected_cache in ("MISS", "HIT"):
        response = gateway.get(path)
        assert response.status_code == 200, response.text
        assert response.headers["X-Gateway"] == "lab4"
        assert response.headers["X-Cache"] == expected_cache

        space = response.json()
        assert space["id"] == free_space["id"]
        assert space["number"] == free_space["number"]
        assert space["status"] == "FREE"


def test_status_change_through_gateway_invalidates_cache(gateway, free_space):
    path = f"/api/spaces/{free_space['id']}"
    assert gateway.get(path).headers["X-Cache"] == "MISS"
    assert gateway.get(path).headers["X-Cache"] == "HIT"

    changed = set_status(gateway, free_space["id"], "OCCUPIED")
    assert changed.status_code == 200, changed.text
    assert changed.headers["X-Gateway"] == "lab4"
    assert changed.json()["status"] == "OCCUPIED"

    after = gateway.get(path)
    assert after.status_code == 200
    assert after.headers["X-Cache"] == "MISS"
    assert after.json()["status"] == "OCCUPIED"
    assert gateway.get(path).headers["X-Cache"] == "HIT"


def test_create_and_read_reservation_through_gateway(gateway, free_space):
    payload = {"space_id": free_space["id"], "user_id": f"user-{uuid4().hex[:6]}"}
    created = gateway.post("/api/reservations", json=payload)
    assert created.status_code == 201, created.text
    assert created.headers["X-Gateway"] == "lab4"
    reservation = created.json()
    assert reservation["space_id"] == payload["space_id"]
    assert reservation["user_id"] == payload["user_id"]
    assert reservation["status"] == "ACTIVE"

    path = f"/api/reservations/{reservation['id']}"
    for expected_cache in ("MISS", "HIT"):
        fetched = gateway.get(path)
        assert fetched.status_code == 200
        assert fetched.headers["X-Gateway"] == "lab4"
        assert fetched.headers["X-Cache"] == expected_cache
        assert fetched.json() == reservation

    listing = gateway.get("/api/reservations")
    assert listing.status_code == 200
    assert reservation["id"] in [item["id"] for item in listing.json()]


def test_business_rule_violation_is_forwarded_as_409(gateway, free_space):
    space_id = free_space["id"]
    assert set_status(gateway, space_id, "OCCUPIED").status_code == 200

    rejected = set_status(gateway, space_id, "RESERVED")
    assert rejected.status_code == 409
    assert rejected.headers["X-Gateway"] == "lab4"
    assert "OCCUPIED" in rejected.json()["detail"]

    # odrzucona operacja nie zmienia stanu
    assert gateway.get(f"/api/spaces/{space_id}").json()["status"] == "OCCUPIED"


def test_reservation_errors_are_forwarded_by_gateway(gateway, free_space):
    space_id = free_space["id"]
    assert set_status(gateway, space_id, "OCCUPIED").status_code == 200

    occupied = gateway.post(
        "/api/reservations", json={"space_id": space_id, "user_id": "u1"}
    )
    assert occupied.status_code == 409
    assert occupied.json() == {"detail": "Space not available"}
    assert occupied.headers["X-Gateway"] == "lab4"

    unknown = gateway.post(
        "/api/reservations", json={"space_id": 2**31 - 1, "user_id": "u1"}
    )
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Space not found"}

    invalid = gateway.post("/api/reservations", json={"space_id": space_id})
    assert invalid.status_code == 422
    assert isinstance(invalid.json()["detail"], list)
    assert invalid.headers["X-Gateway"] == "lab4"


def test_missing_route_differs_from_missing_resource(gateway):
    no_route = gateway.get("/not-a-route")
    assert no_route.status_code == 404
    assert "X-Gateway" not in no_route.headers

    no_space = gateway.get(f"/api/spaces/{2**31 - 1}")
    assert no_space.status_code == 404
    assert no_space.headers["X-Gateway"] == "lab4"
    assert "detail" in no_space.json()


def test_reservation_event_reserves_space_through_gateway(gateway, free_space):
    space_id = free_space["id"]
    path = f"/api/spaces/{space_id}"
    assert gateway.get(path).headers["X-Cache"] == "MISS"

    created = gateway.post("/api/reservations", json={"space_id": space_id, "user_id": "jan"})
    assert created.status_code == 201, created.text

    # zdarzenie czeka w kolejce, dopóki Parking Service go nie odbierze
    consumed = gateway.post("/api/spaces/consume-events")
    assert consumed.status_code == 200, consumed.text
    assert consumed.headers["X-Gateway"] == "lab4"
    assert consumed.json()["applied"] >= 1

    after = gateway.get(path)
    assert after.json()["status"] == "RESERVED"
    assert after.headers["X-Cache"] == "MISS"
