"""One tool-free JSON question to a model through Microsoft Agent Framework, for the pilot watcher.

The framework's types stay in this package; callers pass and get plain values.
"""

from collections.abc import Mapping

from agent_framework import ChatOptions, Content, Message, SupportsChatGetResponse

from drover.agents.summary import SummaryAnswer, _nonnegative_int


async def ask_json(
    client: SupportsChatGetResponse[ChatOptions[None]],
    instruction: str,
    text: str,
    *,
    picture: tuple[bytes, str] | None,
    max_tokens: int,
    schema: Mapping[str, object],
    schema_name: str,
) -> SummaryAnswer:
    """Ask once with a JSON schema as the response format, and return the text and token use."""
    contents = [Content.from_text(text)]
    if picture is not None:
        contents.append(Content.from_data(picture[0], picture[1]))
    messages = [
        Message(role="system", contents=[Content.from_text(instruction)]),
        Message(role="user", contents=contents),
    ]
    response = await client.get_response(
        messages,
        options={
            "max_tokens": max_tokens,
            "tools": [],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": dict(schema)},
            },
        },
    )
    answer = "".join(message.text or "" for message in response.messages)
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
        answer,
        _nonnegative_int(usage.get("input_token_count")),
        _nonnegative_int(usage.get("output_token_count")),
        _nonnegative_int(usage.get("cache_read_input_token_count")),
    )
