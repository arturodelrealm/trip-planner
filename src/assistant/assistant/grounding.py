"""Checks that what the model says comes from this turn's tool results, or from what the
user said. Shared by the assistant, which asks the model to revise an answer that fails, and
by the evaluations."""

import re
import unicodedata
from collections.abc import Iterable, Iterator
from decimal import Decimal, InvalidOperation
from typing import Any

# Models rewrite hyphens, spaces, and brackets as typographic look-alikes ("t\u2011123",
# "2\u202f211.80", "\u3010id\u3011"), which would hide an offer id or an amount from an
# exact comparison.
_ASCII = str.maketrans(
    dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-")
    | dict.fromkeys("\u00a0\u2007\u2009\u202f", " ")
    | {"\u3010": "[", "\u3011": "]"}
)

# Thousands may be grouped with commas or spaces ("2,211.80", "2 211.80").
_NUMBER = r"\d{1,3}(?:[, ]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
# Amounts tied to a currency marker; bare numbers (dates, travelers, nights) are not prices.
_AMOUNT = re.compile(
    rf"(?:US\$|\$|\bUSD)\s*({_NUMBER})|({_NUMBER})\s*(?:USD\b|dollars\b)", re.IGNORECASE
)
_NUMERIC_TEXT = re.compile(r"-?\d+(?:\.\d+)?")
# The citation format the system prompt asks for: Title [offer-id]. Ids have no spaces.
_CITED_ID = re.compile(r"\[([A-Za-z0-9][A-Za-z0-9._:-]*)\]")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_ASCII)


def mentions(text: str, needle: str) -> bool:
    return normalize(needle).casefold() in normalize(text).casefold()


def amounts(text: str) -> set[Decimal]:
    found = set()
    for match in _AMOUNT.finditer(normalize(text)):
        raw = re.sub(r"[, ]", "", match.group(1) or match.group(2))
        try:
            found.add(Decimal(raw))
        except InvalidOperation:
            continue
    return found


def _leaves(outputs: Iterable[Any]) -> Iterator[Any]:
    for output in outputs:
        if isinstance(output, dict):
            yield from _leaves(output.values())
        elif isinstance(output, list):
            yield from _leaves(output)
        else:
            yield output


def tool_numbers(outputs: Iterable[Any]) -> set[Decimal]:
    """Every number in the tool results, including amounts serialized as strings. Negative
    values also count by magnitude: "$50 over budget" reports a remaining of -50.00."""
    found: set[Decimal] = set()
    for value in _leaves(outputs):
        if isinstance(value, bool):
            continue
        if isinstance(value, int | float) or (
            isinstance(value, str) and _NUMERIC_TEXT.fullmatch(value)
        ):
            number = Decimal(str(value))
            found.update({number, abs(number)})
    return found


def ungrounded_amounts(
    text: str, tool_outputs: Iterable[Any], stated: Iterable[str] = ()
) -> list[Decimal]:
    """Amounts in the answer that no tool result contains and the user did not state (a
    budget limit the user gave may be repeated), smallest first."""
    known = tool_numbers(tool_outputs).union(*(amounts(said) for said in stated))
    return sorted(amounts(text) - known)


def unknown_offer_ids(text: str, tool_outputs: Iterable[Any]) -> list[str]:
    """Offer ids the answer cites as `[offer-id]` that no tool result contains."""
    known = {value for value in _leaves(tool_outputs) if isinstance(value, str)}
    return sorted({cited for cited in _CITED_ID.findall(normalize(text)) if cited not in known})
