import sqlite3

from fastapi.testclient import TestClient

from app.main import create_app
from tests.fakes import FakeEurekaClient

FULL_LOT = {
    "name": "Parking Centrum",
    "address": "ul. Długa 12",
    "city": "Kraków",
    "opening_hours": "06:00–22:00",
    "description": "Parking przy rynku, wjazd od ul. Krótkiej.",
}


def test_lot_with_details_is_saved_and_read_back(client):
    created = client.post("/parking-lots", json=FULL_LOT)
    assert created.status_code == 201
    assert created.json() | {"id": None, "spaces_total": None} == FULL_LOT | {"id": None, "spaces_total": None}

    fetched = client.get(f"/parking-lots/{created.json()['id']}").json()
    for key, value in FULL_LOT.items():
        assert fetched[key] == value


def test_old_request_without_details_still_works(client):
    created = client.post("/parking-lots", json={"name": "Stary klient", "address": "x"})
    assert created.status_code == 201
    body = created.json()
    assert body["city"] is None
    assert body["opening_hours"] is None
    assert body["description"] is None


def test_empty_or_too_long_details_are_rejected_with_422(client):
    too_long = FULL_LOT | {"name": "Inny", "description": "x" * 301}
    assert client.post("/parking-lots", json=too_long).status_code == 422
    empty_city = FULL_LOT | {"name": "Inny", "city": ""}
    assert client.post("/parking-lots", json=empty_city).status_code == 422


def test_spaces_total_counts_only_spaces_of_that_lot(client):
    other = client.post("/parking-lots", json=FULL_LOT).json()
    assert other["spaces_total"] == 0

    client.post(f"/parking-lots/{other['id']}/spaces", json={"number": "B-01"})
    client.post(f"/parking-lots/{other['id']}/spaces", json={"number": "B-02"})
    client.post("/parking-lots/1/spaces", json={"number": "A-04"})

    totals = {lot["id"]: lot["spaces_total"] for lot in client.get("/parking-lots").json()}
    assert totals == {1: 4, other["id"]: 2}
    assert client.get(f"/parking-lots/{other['id']}").json()["spaces_total"] == 2


def test_old_database_without_new_columns_is_upgraded_and_keeps_data(tmp_path, monkeypatch, fake_redis, broker):
    monkeypatch.setenv("CACHE_PREFIX", "test:schema-upgrade")
    db_file = tmp_path / "old.db"
    with sqlite3.connect(db_file) as old:
        old.execute(
            "CREATE TABLE parking_lots (id INTEGER PRIMARY KEY, name VARCHAR(100) UNIQUE, address VARCHAR(200))"
        )
        old.execute("INSERT INTO parking_lots (name, address) VALUES ('Parking Archiwalny', 'ul. Stara 1')")
    url = "sqlite:///" + db_file.as_posix()

    app = create_app(
        database_url=url, redis_client=fake_redis, eureka_client=FakeEurekaClient(), event_broker=broker
    )
    with TestClient(app) as client:
        lots = client.get("/parking-lots").json()
        assert [lot["name"] for lot in lots] == ["Parking Archiwalny"]
        assert lots[0]["city"] is None
        created = client.post("/parking-lots", json=FULL_LOT)
        assert created.status_code == 201
        assert created.json()["city"] == "Kraków"
