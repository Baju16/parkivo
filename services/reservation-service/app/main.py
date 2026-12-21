import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, HTTPException, Request, Response
from py_eureka_client.eureka_client import EurekaClient
from pydantic import BaseModel, Field

from app import db_models  # noqa: F401  rejestruje tabele w Base.metadata
from app.cache import JsonCache, make_redis
from app.database import Base, make_database
from app.messaging import BrokerUnavailableError, RabbitEventBroker
from app.repository import ReservationRepository

PARKING_SERVICE = "PARKING-SERVICE"
ROUTING_KEY = "reservation.created"


class ReservationCreate(BaseModel):
    space_id: int
    user_id: str = Field(min_length=1, max_length=50)


class Reservation(ReservationCreate):
    id: int
    status: str = "ACTIVE"


def create_app(
    eureka_client: EurekaClient | None = None,
    event_broker=None,
    database_url=None,
    redis_client=None,
) -> FastAPI:
    # Klient tylko się tworzy; połączenie z Eureką nawiązuje dopiero start() w lifespan.
    client = eureka_client if eureka_client is not None else EurekaClient(
        eureka_server=os.getenv("EUREKA_SERVER_URL", "http://127.0.0.1:8761"),
        eureka_context="/eureka",
        app_name=os.getenv("SERVICE_NAME", "RESERVATION-SERVICE"),
        instance_ip=os.getenv("INSTANCE_IP", "127.0.0.1"),
        instance_host=os.getenv("INSTANCE_HOST", "localhost"),
        instance_port=int(os.getenv("SERVICE_PORT", "8102")),
        strict_service_error_policy=False,
    )

    broker = event_broker if event_broker is not None else RabbitEventBroker()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # własna baza tej usługi; nie dotyka bazy Parking Service
        engine, sessions = make_database(
            database_url or os.getenv("DATABASE_URL", "sqlite:///./reservations.db")
        )
        cache_client = None
        try:
            cache_client = redis_client if redis_client is not None else make_redis(
                os.getenv("REDIS_URL", "redis://localhost:6379/0")
            )
            Base.metadata.create_all(engine)
            app.state.repository = ReservationRepository(sessions)
            app.state.cache = JsonCache(
                cache_client,
                prefix=os.environ["CACHE_PREFIX"],
                ttl=int(os.getenv("CACHE_TTL_SECONDS", "60")),
                resource_name="reservation",
            )
            app.state.eureka_client = client
            app.state.event_broker = broker
            try:
                await client.start()
                yield
            finally:
                await client.stop()
        finally:
            try:
                if cache_client is not None:
                    cache_client.close()
            finally:
                engine.dispose()

    app = FastAPI(
        title="Reservation Service",
        version="0.1.0",
        lifespan=lifespan,
        root_path="/api",
        docs_url="/reservations/docs",
        openapi_url="/reservations/openapi.json",
        redoc_url=None,
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "reservation-service"}

    @app.post("/reservations", response_model=Reservation, status_code=201)
    async def create_reservation(data: ReservationCreate, request: Request):
        try:
            space = await request.app.state.eureka_client.do_service(
                PARKING_SERVICE,
                f"/spaces/{data.space_id}",
                return_type="json",
                timeout=2,
            )
        except HTTPError as exc:
            if exc.code == 404:
                raise HTTPException(status_code=404, detail="Space not found") from exc
            raise HTTPException(
                status_code=502, detail="Parking Service returned an HTTP error"
            ) from exc
        except (URLError, TimeoutError) as exc:
            raise HTTPException(
                status_code=503, detail="Parking Service is unavailable"
            ) from exc

        if space.get("status") != "FREE":
            raise HTTPException(status_code=409, detail="Space not available")

        repository = request.app.state.repository
        reservation = Reservation(**repository.create(data.space_id, data.user_id))

        event = {
            "event_id": f"evt-{uuid.uuid4().hex}",
            "event_type": "ReservationCreated",
            "reservation_id": reservation.id,
            "space_id": reservation.space_id,
            "user_id": reservation.user_id,
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            request.app.state.event_broker.publish(ROUTING_KEY, event)
        except BrokerUnavailableError as exc:
            # bez zdarzenia Parking Service nie zablokuje miejsca, więc cofamy zapis
            repository.delete(reservation.id)
            # wpis mógł nie powstać, ale usunięcie chroni przed odczytem cofniętej rezerwacji
            request.app.state.cache.delete(reservation.id)
            raise HTTPException(
                status_code=503, detail="Message broker is unavailable"
            ) from exc
        return reservation

    @app.get("/reservations/{reservation_id}", response_model=Reservation)
    def get_reservation(reservation_id: int, request: Request, response: Response):
        cache = request.app.state.cache
        cached, source = cache.get(reservation_id)
        if cached is not None:
            response.headers["X-Cache"] = source
            return cached
        try:
            result = request.app.state.repository.get(reservation_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        payload = Reservation.model_validate(result).model_dump(mode="json")
        if source != "BYPASS" and not cache.put(reservation_id, payload):
            source = "BYPASS"
        response.headers["X-Cache"] = source
        return payload

    @app.get("/reservations", response_model=list[Reservation])
    def list_reservations(request: Request):
        return request.app.state.repository.list()

    return app


app = create_app()
