from pydantic import BaseModel, Field
from enum import Enum

class SpaceStatus(str, Enum):
    FREE = "FREE"
    RESERVED = "RESERVED"
    OCCUPIED = "OCCUPIED"
    OUT_OF_SERVICE = "OUT_OF_SERVICE"

class SpaceType(str, Enum):
    STANDARD = "STANDARD"
    DISABLED = "DISABLED"
    EV = "EV"  #ELECTRIC VEHICLE

class ParkingLotCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    address: str = Field(min_length=1, max_length=200)
    # pola opcjonalne: starsi klienci nadal mogą wysyłać tylko name i address
    city: str | None = Field(default=None, min_length=1, max_length=100)
    opening_hours: str | None = Field(default=None, min_length=1, max_length=50)  # np. "całodobowo"
    description: str | None = Field(default=None, min_length=1, max_length=300)

class ParkingLot(ParkingLotCreate):
    id: int
    spaces_total: int = 0  # liczone z tabeli miejsc, nie zapisywane

class SpaceCreate(BaseModel):
    number: str = Field(min_length=1, max_length=10) #np.A-12
    type: SpaceType = SpaceType.STANDARD

class ParkingSpace(SpaceCreate):
    id: int
    parking_lot_id: int
    status: SpaceStatus = SpaceStatus.FREE

class StatusUpdate(BaseModel):
    status: SpaceStatus
