import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from py_eureka_client.eureka_client import EurekaClient
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import db_models  # noqa: F401  rejestruje tabele w Base.metadata
from app.cache import JsonCache, make_redis
from app.database import Base, make_database
from app.messaging import BrokerUnavailableError, RabbitEventBroker
from app.models import ParkingLot, ParkingLotCreate, ParkingSpace, SpaceCreate, SpaceStatus, SpaceType, StatusUpdate
from app.repository import ParkingRepository
from app.schema import upgrade_schema

logger = logging.getLogger(__name__)

RESERVATION_QUEUE = "parking.reservation-events"
RESERVATION_ROUTING_KEY = "reservation.created"


def create_app(database_url=None, redis_client=None, eureka_client=None, event_broker=None) -> FastAPI:
    # Klient tylko się tworzy; połączenie z Eureką nawiązuje dopiero start() w lifespan.
    client = eureka_client if eureka_client is not None else EurekaClient(
        eureka_server=os.getenv("EUREKA_SERVER_URL", "http://127.0.0.1:8761"),
        eureka_context="/eureka",
        app_name=os.getenv("SERVICE_NAME", "PARKING-SERVICE"),
        instance_ip=os.getenv("INSTANCE_IP", "127.0.0.1"),
        instance_host=os.getenv("INSTANCE_HOST", "localhost"),
        instance_port=int(os.getenv("SERVICE_PORT", "8101")),
        strict_service_error_policy=False,
    )
    broker = event_broker if event_broker is not None else RabbitEventBroker()

    @asynccontextmanager
    async def storage_lifespan(app: FastAPI):
        engine, sessions = make_database(
            database_url or os.getenv("DATABASE_URL", "sqlite:///./app.db")
        )
        client = None
        try:
            client = redis_client if redis_client is not None else make_redis(
                os.getenv("REDIS_URL", "redis://localhost:6379/0")
            )
            Base.metadata.create_all(engine)
            added = upgrade_schema(engine)
            if added:
                logger.info("Dodano kolumny parking_lots: %s", ", ".join(added))
            app.state.engine = engine
            app.state.redis = client
            app.state.repository = ParkingRepository(sessions)
            app.state.cache = JsonCache(
                client,
                prefix=os.environ["CACHE_PREFIX"],
                ttl=int(os.getenv("CACHE_TTL_SECONDS", "60")),
                resource_name="space",
            )
            app.state.repository.seed_if_empty()
            yield
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                engine.dispose()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # baza i cache -> start klienta Eureka -> żądania -> stop klienta -> zamknięcie zasobów
        async with storage_lifespan(app):
            app.state.eureka_client = client
            app.state.event_broker = broker
            # kolejka i binding od startu, żeby zdarzenia nie przepadały przed pierwszym odbiorem
            try:
                await asyncio.to_thread(broker.bind_queue, RESERVATION_QUEUE, RESERVATION_ROUTING_KEY)
            except BrokerUnavailableError:
                logger.warning("RabbitMQ niedostępny przy starcie; kolejka zostanie utworzona przy odbiorze")
            try:
                await client.start()
                yield
            finally:
                await client.stop()

    app = FastAPI(
        title="Parking Service",
        description="Student microservice for LAB3",
        version="0.3.0",
        lifespan=lifespan,
        root_path="/api",
        docs_url="/parking/docs",
        openapi_url="/parking/openapi.json",
        redoc_url=None
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "parking-service"}

    @app.get("/ready")
    def readiness(request: Request):
        try:
            with request.app.state.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            db_ok = True
        except SQLAlchemyError:
            db_ok = False
        try:
            cache_ok = bool(request.app.state.redis.ping())
        except RedisError:
            cache_ok = False

        status = "ok" if (db_ok and cache_ok) else ("degraded" if db_ok else "error")
        return JSONResponse(
            status_code=200 if db_ok else 503,
            content={
                "service": "parking-service",
                "status": status,
                "database": "ok" if db_ok else "down",
                "cache": "ok" if cache_ok else "down",
            },
        )

    @app.get("/parking-lots", response_model=list[ParkingLot])
    def list_lots(request: Request):
        return request.app.state.repository.list_lots()

    @app.post("/parking-lots", response_model=ParkingLot, status_code=201)
    def create_lot(data: ParkingLotCreate, request: Request):
        try:
            return request.app.state.repository.create_lot(data)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/parking-lots/{lot_id}", response_model=ParkingLot)
    def get_lot(lot_id: int, request: Request):
        try:
            return request.app.state.repository.get_lot(lot_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/parking-lots/{lot_id}/spaces", response_model=list[ParkingSpace])
    def list_spaces(
            lot_id: int,
            request: Request,
            status: SpaceStatus | None = None,
            type: SpaceType | None = None,
    ):
        try:
            return request.app.state.repository.list_spaces(lot_id, status, type)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/parking-lots/{lot_id}/spaces", response_model=ParkingSpace, status_code=201)
    def create_space(lot_id: int, data: SpaceCreate, request: Request):
        try:
            return request.app.state.repository.create_space(lot_id, data)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/spaces/{space_id}", response_model=ParkingSpace)
    def get_space(space_id: int, request: Request, response: Response):
        repository = request.app.state.repository
        cache = request.app.state.cache
        cached, source = cache.get(space_id)
        if cached is not None:
            response.headers["X-Cache"] = source
            return cached
        try:
            result = repository.get_space(space_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        payload = ParkingSpace.model_validate(result).model_dump(mode="json")
        if source != "BYPASS" and not cache.put(space_id, payload):
            source = "BYPASS"
        response.headers["X-Cache"] = source
        return payload

    @app.patch("/spaces/{space_id}/status", response_model=ParkingSpace)
    def update_space_status(space_id: int, body: StatusUpdate, request: Request):
        try:
            updated = request.app.state.repository.update_status(space_id, body.status)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # unieważnienie dopiero po commicie w bazie
        request.app.state.cache.delete(space_id)
        return updated

    @app.post("/spaces/consume-events")
    def consume_reservation_events(request: Request):
        repository = request.app.state.repository
        cache = request.app.state.cache
        counts = {"applied": 0, "rejected": 0, "duplicate": 0, "ignored": 0}

        def handle_event(event):
            # czytamy tylko potrzebne pola; nieznane zdarzenie potwierdzamy i pomijamy
            if not isinstance(event, dict) or event.get("event_type") != "ReservationCreated":
                counts["ignored"] += 1
                return
            event_id = event.get("event_id")
            space_id = event.get("space_id")
            if not isinstance(event_id, str) or not event_id or type(space_id) is not int:
                counts["ignored"] += 1
                return
            outcome = repository.apply_reservation_event(event_id, space_id)
            counts[outcome] += 1
            # po commicie; przy duplikacie też, bo poprzednia próba mogła nie usunąć wpisu
            if outcome != "rejected" and not cache.delete(space_id):
                # wyjątek -> NACK z requeue, a ponowienie dokończy unieważnienie
                raise RedisError("Cache invalidation failed")

        broker = request.app.state.event_broker
        try:
            broker.bind_queue(RESERVATION_QUEUE, RESERVATION_ROUTING_KEY)
            consumed = broker.consume_available(RESERVATION_QUEUE, handle_event)
        except (BrokerUnavailableError, RedisError) as exc:
            raise HTTPException(
                status_code=503, detail="Event processing is temporarily unavailable"
            ) from exc

        return {
            "consumed_messages": consumed,
            "unique_events_processed": counts["applied"] + counts["rejected"],
            **counts,
        }

    return app


app = create_app()
