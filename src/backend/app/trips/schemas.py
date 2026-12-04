import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.money import Currency, MoneyAmount
from app.trips.constants import MAX_TRAVELERS, MIN_TRAVELERS, TripRole

# Destination bounds match the provider's SearchRequest.destination.
_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class TripCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: _Name
    destinations: list[_Name] = Field(min_length=1, max_length=20)
    starts_on: date
    ends_on: date
    travelers: int = Field(ge=MIN_TRAVELERS, le=MAX_TRAVELERS)
    budget_amount: Annotated[MoneyAmount, Field(ge=0)]


class TripUpdate(TripCreate):
    """Replaces every editable trip detail at once."""

    expected_version: int = Field(ge=1)


# Organizer is not grantable: each trip keeps exactly its creator as organizer.
GrantableRole = Literal[TripRole.VIEWER, TripRole.EDITOR]


class MemberCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    role: GrantableRole
    expected_version: int = Field(ge=1)


class MemberUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: GrantableRole
    expected_version: int = Field(ge=1)


class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    username: str
    display_name: str
    role: TripRole


class TripMembersOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    trip_version: int
    members: list[MemberOut]


class TripOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    destinations: list[str]
    starts_on: date
    ends_on: date
    travelers: int
    budget_amount: MoneyAmount
    currency: Currency = Currency.USD
    version: int
    role: TripRole
    created_at: datetime
