import json
from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from app.core.money import MoneyAmount


class _Priced(BaseModel):
    amount: MoneyAmount


@pytest.mark.parametrize(
    ("raw", "stored", "serialized"),
    [
        ("10", Decimal("10"), "10.00"),
        ("10.5", Decimal("10.5"), "10.50"),
        ("1234567890.12", Decimal("1234567890.12"), "1234567890.12"),
        (19.99, Decimal("19.99"), "19.99"),
        (0, Decimal("0"), "0.00"),
    ],
)
def test_money_amount_keeps_exact_decimals_and_serializes_two_decimal_strings(
    raw: object, stored: Decimal, serialized: str
) -> None:
    from_json = _Priced.model_validate_json(json.dumps({"amount": raw}))
    parsed = _Priced.model_validate({"amount": raw})

    assert isinstance(parsed.amount, Decimal)
    assert parsed.amount == stored
    assert from_json.amount == stored
    assert parsed.model_dump(mode="json") == {"amount": serialized}


@pytest.mark.parametrize(
    "raw",
    ["10.005", "12345678901.00", "NaN", "Infinity", "abc"],
    ids=["three-decimals", "thirteen-digits", "nan", "infinity", "not-a-number"],
)
def test_money_amount_rejects_values_that_are_not_cents(raw: str) -> None:
    with pytest.raises(ValidationError):
        _Priced.model_validate({"amount": raw})
