from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db_models import ParkingLotRow, ParkingSpaceRow, ProcessedEventRow
from app.models import ParkingLotCreate, SpaceCreate, SpaceStatus, SpaceType

ALLOWED_TRANSITIONS = {
    SpaceStatus.FREE: {SpaceStatus.RESERVED, SpaceStatus.OCCUPIED, SpaceStatus.OUT_OF_SERVICE},
    SpaceStatus.RESERVED: {SpaceStatus.FREE, SpaceStatus.OCCUPIED, SpaceStatus.OUT_OF_SERVICE},
    SpaceStatus.OCCUPIED: {SpaceStatus.FREE, SpaceStatus.OUT_OF_SERVICE},
    SpaceStatus.OUT_OF_SERVICE: {SpaceStatus.FREE},
}


def is_unique_violation(exc: IntegrityError) -> bool:
    return "UNIQUE" in str(exc.orig).upper()


def lot_payload(row: ParkingLotRow, spaces_total: int = 0) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "address": row.address,
        "city": row.city,
        "opening_hours": row.opening_hours,
        "description": row.description,
        "spaces_total": spaces_total,
    }


def count_spaces(db, lot_id: int | None = None) -> dict[int, int]:
    """Liczba miejsc na parking (jedno zapytanie GROUP BY zamiast zapytania na każdy parking)."""
    query = select(ParkingSpaceRow.parking_lot_id, func.count()).group_by(
        ParkingSpaceRow.parking_lot_id
    )
    if lot_id is not None:
        query = query.where(ParkingSpaceRow.parking_lot_id == lot_id)
    return dict(db.execute(query).all())


def space_payload(row: ParkingSpaceRow) -> dict:
    return {
        "id": row.id,
        "parking_lot_id": row.parking_lot_id,
        "number": row.number,
        "type": row.type,
        "status": row.status,
    }


class ParkingRepository:
    """Każda operacja ma własną sesję; zmiana kończy się commitem albo rollbackiem."""

    def __init__(self, sessions):
        self.sessions = sessions

    def list_lots(self) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(select(ParkingLotRow).order_by(ParkingLotRow.id)).all()
            totals = count_spaces(db)
            return [lot_payload(r, totals.get(r.id, 0)) for r in rows]

    def get_lot(self, lot_id: int) -> dict:
        with self.sessions() as db:
            row = db.get(ParkingLotRow, lot_id)
            if row is None:
                raise LookupError(f"Parking lot {lot_id} not found")
            return lot_payload(row, count_spaces(db, lot_id).get(lot_id, 0))

    def create_lot(self, data: ParkingLotCreate) -> dict:
        try:
            with self.sessions.begin() as db:
                exists = db.scalar(
                    select(ParkingLotRow.id).where(ParkingLotRow.name == data.name)
                )
                if exists is not None:
                    raise ValueError(
                        f"Parking lot with name '{data.name}' already exists"
                    )
                row = ParkingLotRow(
                    name=data.name,
                    address=data.address,
                    city=data.city,
                    opening_hours=data.opening_hours,
                    description=data.description,
                )
                db.add(row)
                db.flush()
                return lot_payload(row)
        except IntegrityError as exc:
            if not is_unique_violation(exc):
                raise
            raise ValueError(
                f"Parking lot with name '{data.name}' already exists"
            ) from exc

    def list_spaces(
        self,
        lot_id: int,
        status: SpaceStatus | None = None,
        type: SpaceType | None = None,
    ) -> list[dict]:
        with self.sessions() as db:
            if db.get(ParkingLotRow, lot_id) is None:
                raise LookupError(f"Parking lot {lot_id} not found")
            query = select(ParkingSpaceRow).where(ParkingSpaceRow.parking_lot_id == lot_id)
            if status is not None:
                query = query.where(ParkingSpaceRow.status == status.value)
            if type is not None:
                query = query.where(ParkingSpaceRow.type == type.value)
            rows = db.scalars(query.order_by(ParkingSpaceRow.id))
            return [space_payload(r) for r in rows]

    def get_space(self, space_id: int) -> dict:
        with self.sessions() as db:
            row = db.get(ParkingSpaceRow, space_id)
            if row is None:
                raise LookupError(f"Space {space_id} not found")
            return space_payload(row)

    def create_space(self, lot_id: int, data: SpaceCreate) -> dict:
        message = f"Space {data.number} already exists in parking lot {lot_id}"
        try:
            with self.sessions.begin() as db:
                if db.get(ParkingLotRow, lot_id) is None:
                    raise LookupError(f"Parking lot {lot_id} not found")
                exists = db.scalar(
                    select(ParkingSpaceRow.id).where(
                        ParkingSpaceRow.parking_lot_id == lot_id,
                        ParkingSpaceRow.number == data.number,
                    )
                )
                if exists is not None:
                    raise ValueError(message)
                row = ParkingSpaceRow(
                    parking_lot_id=lot_id,
                    number=data.number,
                    type=data.type.value,
                    status=SpaceStatus.FREE.value,
                )
                db.add(row)
                db.flush()
                return space_payload(row)
        except IntegrityError as exc:
            if not is_unique_violation(exc):
                raise
            raise ValueError(message) from exc

    def update_status(self, space_id: int, new_status: SpaceStatus) -> dict:
        # odczyt stanu -> sprawdzenie reguły -> zmiana -> commit
        with self.sessions.begin() as db:
            row = db.get(ParkingSpaceRow, space_id)
            if row is None:
                raise LookupError(f"Space {space_id} not found")
            current = SpaceStatus(row.status)
            if new_status not in ALLOWED_TRANSITIONS[current]:
                raise ValueError(
                    f"Niedozwolona zmiana statusu: {current.value} -> {new_status.value}"
                )
            row.status = new_status.value
            db.flush()
            return space_payload(row)

    def apply_reservation_event(self, event_id: str, space_id: int) -> str:
        """Idempotentne zastosowanie ReservationCreated: applied, rejected albo duplicate.

        Zmiana statusu i zapis event_id są w jednej transakcji. Zdarzenie, którego
        reguła przejść nie dopuszcza (albo miejsca nie ma), też jest zapisywane,
        żeby nie wracało do kolejki bez końca.
        """
        try:
            with self.sessions.begin() as db:
                if db.get(ProcessedEventRow, event_id) is not None:
                    return "duplicate"
                row = db.get(ParkingSpaceRow, space_id)
                if row is not None and SpaceStatus.RESERVED in ALLOWED_TRANSITIONS[SpaceStatus(row.status)]:
                    row.status = SpaceStatus.RESERVED.value
                    outcome = "applied"
                else:
                    outcome = "rejected"
                db.add(ProcessedEventRow(event_id=event_id, space_id=space_id, outcome=outcome))
            return outcome
        except IntegrityError:
            # równoległe przetworzenie tego samego zdarzenia
            with self.sessions() as db:
                if db.get(ProcessedEventRow, event_id) is not None:
                    return "duplicate"
            raise

    def seed_if_empty(self) -> None:
        """Dane początkowe tylko do pustej bazy — restart nie nadpisuje zmian."""
        with self.sessions() as db:
            if db.scalar(select(ParkingLotRow.id).limit(1)) is not None:
                return
        lot = self.create_lot(
            ParkingLotCreate(name="Parking Szpital", address="ul. lwowska 60")
        )
        self.create_space(lot["id"], SpaceCreate(number="A-01"))
        self.create_space(lot["id"], SpaceCreate(number="A-02", type=SpaceType.EV))
        self.create_space(lot["id"], SpaceCreate(number="A-03", type=SpaceType.DISABLED))
