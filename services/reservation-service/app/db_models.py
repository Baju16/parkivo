from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ReservationRow(Base):
    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    # space_id wskazuje miejsce w Parking Service; bez klucza obcego, bo to cudza baza
    space_id: Mapped[int] = mapped_column()
    user_id: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20))
