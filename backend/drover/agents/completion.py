"""One tool-free answer to a list of messages through Microsoft Agent Framework, for a service that
asks in the compatible chat form. The framework's types stay in this package."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from agent_framework import ChatOptions, Content, Message, SupportsChatGetResponse

from drover.agents.summary import SummaryAnswer, _nonnegative_int

type Role = Literal["system", "user", "assistant"]
# What the providers call an answer that ran out of room.
_CUT = frozenset({"length", "max_tokens", "MAX_TOKENS"})


@dataclass(frozen=True, slots=True)
class Completion:
    answer: SummaryAnswer
    cut: bool
    """The answer stopped at the token limit."""


async def complete(
    client: SupportsChatGetResponse[ChatOptions[None]],
    messages: Sequence[tuple[Role, str]],
    max_tokens: int,
    *,
    json_object: bool,
) -> Completion:
    response = await client.get_response(
        [Message(role=role, contents=[Content.from_text(text)]) for role, text in messages],
        options={
            "max_tokens": max_tokens,
            "tools": [],
            **({"response_format": {"type": "json_object"}} if json_object else {}),
        },
    )
    # The framework takes the usage out of the messages and keeps the sum here.
    usage: Mapping[str, object] = {**(response.usage_details or {})}
    return Completion(
        SummaryAnswer(
            "".join(message.text or "" for message in response.messages),
            _nonnegative_int(usage.get("input_token_count")),
            _nonnegative_int(usage.get("output_token_count")),
            _nonnegative_int(usage.get("cache_read_input_token_count")),
        ),
        response.finish_reason in _CUT,
    )
