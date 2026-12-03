"""Money types shared by every module that stores or exposes prices.

Amounts are USD only, `Decimal` end to end, and never pass through `float`.
"""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import Field, PlainSerializer
from sqlalchemy import Numeric


class Currency(StrEnum):
    USD = "USD"


CENT = Decimal("0.01")

# NUMERIC(12,2): up to 9,999,999,999.99, matching `MoneyAmount`.
MoneyNumeric = Numeric(12, 2, asdecimal=True)

# Accepts a decimal string or a JSON number with at most two decimals; serializes as a
# string with exactly two decimals so clients never parse money as a float.
MoneyAmount = Annotated[
    Decimal,
    Field(max_digits=12, decimal_places=2),
    PlainSerializer(lambda value: str(value.quantize(CENT)), return_type=str, when_used="json"),
]
