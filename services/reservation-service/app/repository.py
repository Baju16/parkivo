from sqlalchemy import select

from app.db_models import ReservationRow


def reservation_payload(row: ReservationRow) -> dict:
    return {
        "id": row.id,
        "space_id": row.space_id,
        "user_id": row.user_id,
        "status": row.status,
    }


class ReservationRepository:
    """Każda operacja ma własną sesję; zmiana kończy się commitem albo rollbackiem."""

    def __init__(self, sessions):
        self.sessions = sessions

    def create(self, space_id: int, user_id: str) -> dict:
        with self.sessions.begin() as db:
            row = ReservationRow(space_id=space_id, user_id=user_id, status="ACTIVE")
            db.add(row)
            db.flush()
            return reservation_payload(row)

    def delete(self, reservation_id: int) -> None:
        with self.sessions.begin() as db:
            row = db.get(ReservationRow, reservation_id)
            if row is not None:
                db.delete(row)

    def get(self, reservation_id: int) -> dict:
        with self.sessions() as db:
            row = db.get(ReservationRow, reservation_id)
            if row is None:
                raise LookupError(f"Reservation {reservation_id} not found")
            return reservation_payload(row)

    def list(self) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(select(ReservationRow).order_by(ReservationRow.id))
            return [reservation_payload(r) for r in rows]
