from app.main import RESERVATION_ROUTING_KEY


def reservation_event(event_id="evt-1", space_id=1):
    return {
        "event_id": event_id,
        "event_type": "ReservationCreated",
        "reservation_id": 7,
        "space_id": space_id,
        "user_id": "jan",
        "occurred_at": "2026-12-07T10:00:00+00:00",
    }


def consume(client):
    return client.post("/spaces/consume-events")


def test_event_reserves_space_and_invalidates_cache(client, broker):
    assert client.get("/spaces/1").headers["X-Cache"] == "MISS"
    assert client.get("/spaces/1").headers["X-Cache"] == "HIT"

    broker.publish(RESERVATION_ROUTING_KEY, reservation_event())
    response = consume(client)
    assert response.status_code == 200
    assert response.json()["consumed_messages"] == 1
    assert response.json()["applied"] == 1

    after = client.get("/spaces/1")
    assert after.json()["status"] == "RESERVED"
    assert after.headers["X-Cache"] == "MISS"
    assert client.get("/spaces/1").headers["X-Cache"] == "HIT"


def test_duplicate_event_changes_state_only_once(client, broker):
    broker.publish(RESERVATION_ROUTING_KEY, reservation_event("evt-dup"))
    assert consume(client).json()["applied"] == 1
    # ręczne zwolnienie miejsca; ponowione to samo zdarzenie nie może go znowu zarezerwować
    assert client.patch("/spaces/1/status", json={"status": "FREE"}).status_code == 200

    broker.publish(RESERVATION_ROUTING_KEY, reservation_event("evt-dup"))
    body = consume(client).json()
    assert body["consumed_messages"] == 1
    assert body["duplicate"] == 1
    assert body["applied"] == 0
    assert client.get("/spaces/1").json()["status"] == "FREE"


def test_event_violating_rule_is_acknowledged_without_change(client, broker):
    assert client.patch("/spaces/1/status", json={"status": "OCCUPIED"}).status_code == 200

    broker.publish(RESERVATION_ROUTING_KEY, reservation_event("evt-occupied"))
    body = consume(client).json()
    assert body["rejected"] == 1
    assert body["unique_events_processed"] == 1
    assert client.get("/spaces/1").json()["status"] == "OCCUPIED"
    # potwierdzone, więc nie wraca do kolejki
    assert consume(client).json()["consumed_messages"] == 0


def test_event_for_missing_space_is_rejected(client, broker):
    broker.publish(RESERVATION_ROUTING_KEY, reservation_event("evt-missing", space_id=999))
    assert consume(client).json()["rejected"] == 1


def test_malformed_event_is_ignored(client, broker):
    broker.publish(RESERVATION_ROUTING_KEY, {"event_type": "ReservationCreated", "space_id": 1})
    body = consume(client).json()
    assert body["ignored"] == 1
    assert client.get("/spaces/1").json()["status"] == "FREE"


def test_broker_down_is_503_and_data_unchanged(client, broker):
    broker.publish(RESERVATION_ROUTING_KEY, reservation_event("evt-down"))
    broker.down = True
    response = consume(client)
    assert response.status_code == 503
    assert "detail" in response.json()
    assert client.get("/spaces/1").json()["status"] == "FREE"

    # po powrocie brokera zdarzenie nadal czeka w kolejce
    broker.down = False
    assert consume(client).json()["applied"] == 1


def test_cache_failure_requeues_event_and_retry_finishes(client, broker, fake_redis):
    client.get("/spaces/1")  # wpis w cache
    broker.publish(RESERVATION_ROUTING_KEY, reservation_event("evt-redis"))

    fake_redis.down = True
    assert consume(client).status_code == 503

    fake_redis.down = False
    body = consume(client).json()
    assert body["consumed_messages"] == 1
    assert body["duplicate"] == 1  # stan zmieniony już przy pierwszej próbie
    after = client.get("/spaces/1")
    assert after.json()["status"] == "RESERVED"
    assert after.headers["X-Cache"] == "MISS"
