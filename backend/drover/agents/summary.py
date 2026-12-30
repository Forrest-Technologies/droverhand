"""Tool-free summary requests through Microsoft Agent Framework."""

from collections.abc import Mapping
from dataclasses import dataclass

from agent_framework import ChatOptions, Content, Message, SupportsChatGetResponse

from drover.agents.runtime import InferenceOptions


@dataclass(frozen=True, slots=True)
class SummaryAnswer:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    finished: bool = True


async def summarize(
    client: SupportsChatGetResponse[ChatOptions[None]],
    instruction: str,
    prompt: str,
    max_tokens: int,
    effort: str | None = None,
    *,
    picture: tuple[bytes, str] | None = None,
) -> SummaryAnswer:
    contents = [Content.from_text(prompt)]
    if picture is not None:
        contents.append(Content.from_data(*picture))
    messages = [
        Message(role="system", contents=[Content.from_text(instruction)]),
        Message(role="user", contents=contents),
    ]
    options = InferenceOptions(max_tokens=max_tokens, tools=[])
    if effort:
        options["reasoning_effort"] = effort
    response = await client.get_response(messages, options=options)
    text = "".join(message.text or "" for message in response.messages)
    usage: Mapping[str, object] = response.usage_details or next(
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
        finished=response.finish_reason in (None, "stop"),
    )


def _nonnegative_int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
