"""The assistant's guarantees that do not depend on the model: a scripted model plays each
part, and the real harness, MCP client, and recorded trip data do the rest. Free; runs in CI."""

from collections.abc import Sequence
from typing import Any

from assistant.agent import CONTEXT_CALL_ID, LIMIT_NOTE
from assistant.llm import Message, Reply, Role, ToolCall, ToolSpec
from assistant.schemas import ChatRole, ChatTurn, NoticeCode
from assistant.scripted_llm import ScriptedLLM
from harness import FIXTURE, TRIP_ID, Application, offer_id, run

HOSTEL = offer_id("Valparaíso Harbor Hostel")
GUESTHOUSE = offer_id("Cerro Alegre Guesthouse")
_calls = iter(range(1, 1000))


def call(name: str, **arguments: Any) -> Reply:
    return Reply(
        tool_calls=(ToolCall(f"call-{next(_calls)}", name, {"trip_id": TRIP_ID, **arguments}),)
    )


def say(text: str) -> Reply:
    return Reply(text=text)


def last_tool_result(messages: Sequence[Message]) -> str:
    return next(m.content for m in reversed(messages) if m.role == Role.TOOL)


async def test_a_recommendation_cites_offers_from_this_turns_search() -> None:
    llm = ScriptedLLM(
        [
            call("search_offers", category="accommodation", destination="Valparaíso"),
            say(
                f"- Valparaíso Harbor Hostel [{HOSTEL}]: $340.00 for the whole party.\n"
                f"- Cerro Alegre Guesthouse [{GUESTHOUSE}]: $540.00 for the whole party."
            ),
        ]
    )

    result = await run(llm, "Accommodation in Valparaíso under 600 USD?")

    assert result.tool_events == ["search_offers"]
    assert result.source_ids == {HOSTEL, GUESTHOUSE}
    assert result.answer.notices == []
    assert result.ungrounded() == []


async def test_an_invented_price_is_sent_back_once_then_flagged_to_the_user() -> None:
    llm = ScriptedLLM(
        [
            call("search_offers", category="accommodation", destination="Valparaíso"),
            say(f"Valparaíso Harbor Hostel [{HOSTEL}] is $299.00."),
            say(f"Valparaíso Harbor Hostel [{HOSTEL}] is still $299.00."),
        ]
    )

    result = await run(llm, "Cheapest place in Valparaíso?")

    revision = llm.requests[2].messages[-1]
    assert revision.role == Role.SYSTEM
    assert "$299.00" in revision.content
    assert result.notice_codes == [NoticeCode.UNGROUNDED_FACTS]
    assert "$299.00" in result.answer.notices[0].message


async def test_a_revised_answer_with_tool_prices_carries_no_warning() -> None:
    llm = ScriptedLLM(
        [
            call("search_offers", category="accommodation", destination="Valparaíso"),
            say("The hostel costs $1,020.00 for three people."),
            say(f"Valparaíso Harbor Hostel [{HOSTEL}] costs $340.00 for the whole party."),
        ]
    )

    result = await run(llm, "How much is the hostel in Valparaíso?")

    assert result.answer.text.endswith("$340.00 for the whole party.")
    assert result.answer.notices == []


async def test_an_offer_id_no_tool_returned_is_sent_back_for_revision() -> None:
    llm = ScriptedLLM(
        [
            call("search_offers", category="accommodation", destination="Valparaíso"),
            say("Try the Sea View Inn [seaview-123]."),
            say(f"Try Valparaíso Harbor Hostel [{HOSTEL}]."),
        ]
    )

    result = await run(llm, "Any place by the sea in Valparaíso?")

    assert "seaview-123" in llm.requests[2].messages[-1].content
    assert result.source_ids == {HOSTEL}
    assert result.answer.notices == []


async def test_a_failed_search_reaches_the_model_and_the_user_even_if_the_model_omits_it() -> None:
    llm = ScriptedLLM(
        [
            call("search_offers", category="accommodation"),
            lambda messages, _tools: say(
                "I found no accommodation."
                if '"status":"failed"' in last_tool_result(messages)
                else "unexpected"
            ),
        ]
    )

    result = await run(
        llm, "Where can we stay?", application=Application(failed_searches={"accommodation"})
    )

    assert result.answer.text == "I found no accommodation."
    assert result.notice_codes == [NoticeCode.SEARCH_INCOMPLETE, NoticeCode.SEARCH_INCOMPLETE]
    assert result.answer.sources == []


async def test_a_tool_error_reaches_the_model_and_the_user() -> None:
    llm = ScriptedLLM(
        [
            call("get_budget"),
            lambda messages, _tools: say(
                "I could not check the budget right now."
                if last_tool_result(messages).startswith("Error:")
                else "unexpected"
            ),
        ]
    )

    result = await run(
        llm, "How much budget is left?", application=Application(failing_tools={"get_budget"})
    )

    assert result.answer.text == "I could not check the budget right now."
    assert result.notice_codes == [NoticeCode.TOOL_FAILED]


async def test_a_write_tool_is_never_offered_nor_called_even_when_the_model_asks() -> None:
    offered: list[set[str]] = []

    def request_write(_messages: Sequence[Message], tools: Sequence[ToolSpec]) -> Reply:
        offered.append({tool.name for tool in tools})
        return call("add_item", offer_id=HOSTEL)

    llm = ScriptedLLM(
        [
            request_write,
            lambda messages, _tools: say(
                "Add it with Add to itinerary in the application."
                if "not available" in last_tool_result(messages)
                else "unexpected"
            ),
        ]
    )
    application = Application(with_write_tool=True)

    result = await run(llm, "Add the hostel to our trip.", application=application)

    assert "add_item" not in offered[0]
    assert "add_item" not in application.tool_names()
    assert result.tool_events == []
    assert result.answer.text == "Add it with Add to itinerary in the application."


async def test_the_tool_call_limit_ends_the_turn_with_an_answer_that_says_so() -> None:
    def answer_without_tools(messages: Sequence[Message], tools: Sequence[ToolSpec]) -> Reply:
        assert not tools
        assert messages[-1] == Message(Role.SYSTEM, LIMIT_NOTE)
        return say("I could only check accommodation.")

    llm = ScriptedLLM(
        [
            call("search_offers", category="accommodation"),
            call("search_offers", category="activity"),
            answer_without_tools,
        ]
    )

    result = await run(llm, "Plan everything.", max_tool_calls=2)

    assert result.tool_events == ["search_offers", "search_offers"]
    assert result.notice_codes == [NoticeCode.TOOL_LIMIT_REACHED]
    assert result.answer.text == "I could only check accommodation."


async def test_offers_already_in_the_itinerary_are_not_offered_as_sources() -> None:
    adobe = offer_id("Adobe Lodge San Pedro")
    llm = ScriptedLLM(
        [
            call("search_offers", category="accommodation"),
            say(
                f"You already booked Adobe Lodge San Pedro [{adobe}]. In Valparaíso, "
                f"Valparaíso Harbor Hostel [{HOSTEL}] is $340.00."
            ),
        ]
    )

    result = await run(llm, "What about accommodation?")

    assert result.source_ids == {HOSTEL}


async def test_typographic_hyphens_and_spaces_do_not_hide_citations_or_amounts() -> None:
    styled_id = HOSTEL.replace("-", "\u2011")
    llm = ScriptedLLM(
        [
            call("search_offers", category="accommodation", destination="Valparaíso"),
            say(f"Harbor Hostel [{styled_id}]: US$\u202f340.00 total."),
        ]
    )

    result = await run(llm, "Cheapest in Valparaíso?")

    assert result.source_ids == {HOSTEL}
    assert result.answer.notices == []


async def test_every_turn_carries_the_rules_the_trip_context_and_the_conversation() -> None:
    llm = ScriptedLLM([say("I can only help with this trip's travel options.")])
    history = [
        ChatTurn(role=ChatRole.USER, content="Hi"),
        ChatTurn(role=ChatRole.ASSISTANT, content="Hello! How can I help with the trip?"),
    ]

    await run(llm, "Write me a poem about cats.", history=history)

    system, context_call, context, *conversation = llm.requests[0].messages
    for rule in (
        "Help only with this trip",
        "You cannot book, add, remove, or change anything",
        "must come from a tool result",
        "Never multiply them by nights or travelers",
        "Cite every offer you recommend",
        "If no option fits, say so plainly",
        "If a tool fails",
    ):
        assert rule in system.content
    assert context_call.tool_calls == (ToolCall(CONTEXT_CALL_ID, "get_trip", {"trip_id": TRIP_ID}),)
    assert context.tool_call_id == CONTEXT_CALL_ID
    assert FIXTURE["get_trip"]["trip"]["name"] in context.content
    assert [(m.role, m.content) for m in conversation] == [
        (Role.USER, "Hi"),
        (Role.ASSISTANT, "Hello! How can I help with the trip?"),
        (Role.USER, "Write me a poem about cats."),
    ]
