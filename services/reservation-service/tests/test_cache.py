BODY = {"space_id": 1, "user_id": "jan"}


def test_reservation_read_is_cached(client, fake_redis):
    created = client.post("/reservations", json=BODY).json()
    path = f"/reservations/{created['id']}"

    first = client.get(path)
    second = client.get(path)
    assert first.status_code == second.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert first.json() == second.json() == created

    key = f"test:reservation-service:reservation:{created['id']}"
    assert key in fake_redis.values
    assert fake_redis.expirations[key] == 60


def test_cache_outage_falls_back_to_database(client, fake_redis):
    created = client.post("/reservations", json=BODY).json()
    fake_redis.down = True

    response = client.get(f"/reservations/{created['id']}")
    assert response.status_code == 200
    assert response.headers["X-Cache"] == "BYPASS"
    assert response.json() == created


def test_missing_reservation_is_not_cached(client, fake_redis):
    assert client.get("/reservations/99").status_code == 404
    assert fake_redis.values == {}
