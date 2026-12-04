"""The grounding check the assistant and the model-backed evaluations rely on."""

from decimal import Decimal

import pytest

from assistant.grounding import amounts, mentions, ungrounded_amounts, unknown_offer_ids

TOOL_OUTPUT = {
    "offers": [{"id": "hostel-1", "price": "1123.20"}, {"id": "tour-2", "price": "90.00"}],
    "budget": {"budget_remaining": "-50.00", "travelers": 3},
}


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("It costs $1,123.20 in total.", {Decimal("1123.20")}),
        ("USD 90 for everyone", {Decimal("90")}),
        ("90 USD per party, or 90 dollars", {Decimal("90")}),
        ("US$\u202f1,123.20", {Decimal("1123.20")}),
        ("3 travelers, 4 nights, January 14, 2031", set()),
    ],
)
def test_only_currency_marked_numbers_count_as_amounts(text: str, found: set[Decimal]) -> None:
    assert amounts(text) == found


def test_amounts_match_tool_values_whatever_their_formatting() -> None:
    answer = "The lodge is $1,123.20, the tour $90, and you are $50.00 over budget."

    assert ungrounded_amounts(answer, [TOOL_OUTPUT]) == []


def test_computed_or_invented_amounts_are_reported() -> None:
    answer = "Both together cost $1,213.20; a night is about $280.80."

    assert ungrounded_amounts(answer, [TOOL_OUTPUT]) == [Decimal("280.80"), Decimal("1213.20")]


def test_cited_offer_ids_must_come_from_a_tool_result() -> None:
    answer = "Stay at Hostel [hostel\u20111] or Seaside [seaside-9]."

    assert unknown_offer_ids(answer, [TOOL_OUTPUT]) == ["seaside-9"]


def test_mentions_ignore_case_and_typographic_look_alikes() -> None:
    assert mentions("See VALPARAÍSO\u00a0HARBOR hostel", "Valparaíso Harbor Hostel")


def test_space_grouped_thousands_are_one_amount() -> None:
    assert amounts("USD 2\u202f211.80 remain") == {Decimal("2211.80")}


def test_amounts_the_user_stated_may_be_repeated() -> None:
    answer = "Nothing costs under $100; the cheapest is $90.00."

    assert ungrounded_amounts(answer, [TOOL_OUTPUT], stated=["Anything under 100 USD?"]) == []


def test_lenticular_brackets_count_as_a_citation() -> None:
    assert unknown_offer_ids("Boat ride \u3010tour-3\u3011", [TOOL_OUTPUT]) == ["tour-3"]
