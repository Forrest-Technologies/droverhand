"""Tool-free summary requests through Microsoft Agent Framework."""

from collections.abc import Mapping
from dataclasses import dataclass

from agent_framework import ChatOptions, Content, Message, SupportsChatGetResponse


@dataclass(frozen=True, slots=True)
class SummaryAnswer:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0


async def summarize(
    client: SupportsChatGetResponse[ChatOptions[None]],
    instruction: str,
    prompt: str,
    max_tokens: int,
) -> SummaryAnswer:
    messages = [
        Message(role="system", contents=[Content.from_text(instruction)]),
        Message(role="user", contents=[Content.from_text(prompt)]),
    ]
    response = await client.get_response(messages, options={"max_tokens": max_tokens, "tools": []})
    text = "".join(message.text or "" for message in response.messages)
    usage: Mapping[str, object] = next(
        (
            content.usage_details
            for message in response.messages
            for content in message.contents
            if content.type == "usage" and content.usage_details is not None
        ),
        {},
    )
    return SummaryAnswer(
        text,
        _nonnegative_int(usage.get("input_token_count")),
        _nonnegative_int(usage.get("output_token_count")),
        _nonnegative_int(usage.get("cache_read_input_token_count")),
    )


def _nonnegative_int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
