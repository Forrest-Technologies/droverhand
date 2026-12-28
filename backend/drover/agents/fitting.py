"""Shape the outgoing copy of every model call so it is smaller and fits the model's context.

Ports, applied in the order the reference server applies them on its way to the model:

- ToolResultSpill.cs: a result of this run's own tools longer than the spill limit is given as
  its opening and end, with a note to read the rest through ``tool_result_read``.
- EarlierToolResults.cs: a result from an earlier run longer than its limit keeps its opening.
- ToolLookupChatClient.cs: unlisted tools are left out of the call, a stored call to one is shown
  as the ``tools_use`` call the model made, and a ``tools_use`` call in the answer becomes the
  real call before anything else reads it.
- RepeatedToolResults.cs, TokenEstimate.cs, RequestCompaction.cs and MeteredModelClient.cs:
  adjacent identical results are folded once no prompt cache is seen, the request is estimated
  and calibrated against reported usage, and a request past the context is fitted by shortening
  old results, dropping old reasoning, then dropping whole old exchanges.

Only the outgoing copy changes. The framework's messages, the stored history and the
``tool_calls`` rows keep everything whole. Each shaped message is decided once and reused, so
the model sees the same version on every call of the run and a provider's prompt cache holds.
"""

import json
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from agent_framework import (
    AgentSession,
    ChatContext,
    ChatMiddleware,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    ContextProvider,
    Message,
    ResponseStream,
    SessionContext,
    SupportsAgentRun,
)

from drover.agents.context import ContextPart, ContextUse, shared_out
from drover.agents.governance import ToolOutcomes, tool_result
from drover.agents.lookup import READ_RESULT_NAME, USE_NAME, ToolLookup, result_text
from drover.policy import UNLIMITED

# How much of a long result's opening and end the model reads at once (ToolResultSpill.cs).
SPILL_HEAD = 6_000
SPILL_TAIL = 2_000
# How much of a shortened earlier result's opening the model still reads (EarlierToolResults.cs).
EARLIER_KEPT = 500
# The run's message property naming the run a stored message belongs to.
RUN_PROPERTY = "drover_run"
# A message given as reference material rather than said by the person (ModelChatMapping.AsReference).
REFERENCE_PROPERTY = "drover_reference"
# Which part of the context a message belongs to, when its role does not say it.
PART_PROPERTY = "drover_part"
_REPEAT_MINIMUM = 512
_REPEATED = "[Output omitted: identical JSON on the next call.]"
_NOTICE = "Earlier parts of this conversation were left out to fit this model."
_DEFAULT_RESERVE = 4096


@dataclass(frozen=True, slots=True)
class FitOptions:
    """What a run's model calls are fitted to. Zero turns a feature off, as in RunOptions."""

    run_id: str
    spill_characters: int = 24_000
    earlier_characters: int = 2_000
    context_tokens: int | None = None
    output_tokens: int | None = None
    keep_recent: int = 6


class ContextTooLong(ValueError):
    """The last message and its files are longer than the model can read."""


def too_long_message(model: str, estimate: int, context: int) -> str:
    return (
        f"The last message and its files are longer than {model} can read "
        f"({estimate:,} of {context:,} tokens). Send a shorter message or fewer files, or choose a "
        "model with a larger context."
    )


# ----------------------------------------------------------------------------- estimates


def text_tokens(length: int) -> int:
    """TokenEstimate.FromLength: five tokens per sixteen characters, rounded up."""
    return (length * 5 + 15) // 16


def _json_length(value: object) -> int:
    if value is None:
        return 4
    if isinstance(value, str):
        return len(value) + 2
    # Rust candidate: json.dumps serializes a whole structured tool result only to count it,
    # once per message per execution (the estimate cache keeps it after that). Benchmark: a run
    # whose history holds 200 structured results of 20-100 KB, CPU per execution. Preserve the
    # compact, non-ASCII-escaping length the provider is sent. Measured (CPython 3.13): 1.05 ms
    # for a 92 KB object, against 0.11 ms to json.loads a 60 KB text result.
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False))


def _result_length(value: object) -> int:
    # The provider sends a text result as it is and anything else as compact JSON.
    return len(value) if isinstance(value, str) else _json_length(value)


def content_tokens(content: Content) -> int:
    kind = content.type
    if kind == "text":
        return text_tokens(len(content.text or ""))
    if kind == "text_reasoning":
        return text_tokens(len(content.text or "")) + text_tokens(len(content.protected_data or ""))
    if kind == "function_call":
        arguments = content.arguments
        length = len(arguments) if isinstance(arguments, str) else _json_length(arguments)
        return (
            text_tokens(len(content.name or ""))
            + text_tokens(len(content.call_id or ""))
            + text_tokens(length)
        )
    if kind == "function_result":
        return text_tokens(len(content.call_id or "")) + text_tokens(_result_length(content.result))
    if kind in {"data", "uri"}:
        return 1600
    return 0


def message_tokens(message: Message) -> int:
    return 4 + sum(content_tokens(content) for content in message.contents)


def tool_tokens(tools: Sequence[object]) -> int:
    total = 0
    for tool in tools:
        name = getattr(tool, "name", "") or ""
        description = getattr(tool, "description", "") or ""
        parameters = getattr(tool, "parameters", None)
        schema = parameters() if callable(parameters) else None
        total += (
            text_tokens(len(name))
            + text_tokens(len(description))
            + text_tokens(_json_length(schema))
        )
    return total


def calibration(measured: int, raw: int) -> float:
    return min(max(measured / max(1, raw), 0.5), 2.0)


# --------------------------------------------------------------------------- results


def spill_note(call_id: str, text: str, limit: int) -> str:
    head = min(SPILL_HEAD, limit * 3 // 4)
    tail = min(SPILL_TAIL, limit // 4)
    return (
        f"[This result is {len(text):,} characters long. Its first {head:,} and last {tail:,} "
        f'characters are shown. Read the rest with {READ_RESULT_NAME} and id "{call_id}": by '
        "offset, or with find to get the lines that contain a word. When a tool takes a filter, a "
        "limit or a list of fields, ask it for only what you need.]\n"
        f"{text[:head]}\n[... {len(text) - head - tail:,} characters left out ...]\n"
        f"{text[len(text) - tail :]}"
    )


def earlier_note(text: str, kept: int) -> str:
    return (
        f"[This result is from an earlier turn. It was {len(text):,} characters long; only the "
        f"first {kept:,} are shown. Call the tool again if you need the rest.]\n{text[:kept]}"
    )


def _results(message: Message, change: Callable[[Content], Content | None]) -> Message:
    """The message with each changed result replaced; the same message when none changes."""
    contents: list[Content] | None = None
    for index, content in enumerate(message.contents):
        if content.type != "function_result":
            continue
        changed = change(content)
        if changed is None:
            continue
        if contents is None:
            contents = list(message.contents)
        contents[index] = changed
    if contents is None:
        return message
    return _copy(message, contents)


def _copy(message: Message, contents: list[Content]) -> Message:
    return Message(
        role=message.role,
        contents=contents,
        author_name=message.author_name,
        message_id=message.message_id,
        additional_properties=dict(message.additional_properties or {}),
    )


def _result(content: Content, text: str) -> Content:
    # Whether the result failed stays with its shortened copy.
    return Content.from_function_result(
        content.call_id or "",
        result=text,
        additional_properties=dict(content.additional_properties or {}) or None,
    )


def spill(message: Message, limit: int, outcomes: ToolOutcomes | None = None) -> Message:
    if limit <= 0:
        return message

    def change(content: Content) -> Content | None:
        text = result_text(tool_result(content, outcomes)[0])
        if len(text) <= limit:
            return None
        return _result(content, spill_note(content.call_id or "", text, limit))

    return _results(message, change)


def shorten_earlier(message: Message, limit: int, outcomes: ToolOutcomes | None = None) -> Message:
    if limit <= 0:
        return message

    def change(content: Content) -> Content | None:
        text = result_text(tool_result(content, outcomes)[0])
        if len(text) <= limit:
            return None
        return _result(content, earlier_note(text, min(limit, EARLIER_KEPT)))

    return _results(message, change)


# ------------------------------------------------------------------------------ fold


def _single_result(message: Message, outcomes: ToolOutcomes | None) -> Content | None:
    if message.role != "tool" or len(message.contents) != 1:
        return None
    content = message.contents[0]
    if content.type != "function_result" or tool_result(content, outcomes)[1]:
        return None
    return content


def _single_call(message: Message, result: Content) -> Content | None:
    if message.role != "assistant":
        return None
    found = None
    for part in message.contents:
        if part.type in {"text", "text_reasoning"}:
            continue
        if found is not None or part.type != "function_call" or part.call_id != result.call_id:
            return None
        found = part
    return found


def _arguments_text(call: Content) -> str:
    arguments = call.arguments
    return arguments if isinstance(arguments, str) else result_text(arguments)


def _recent_from(messages: list[Message], keep_recent: int) -> int:
    """Where the recent window starts. Reference material is not part of the conversation, so facts
    given beside the newest message do not push an older one out of the window."""
    left = max(1, keep_recent)
    for index in range(len(messages) - 1, -1, -1):
        if not _is_reference(messages[index]):
            left -= 1
            if left == 0:
                return index
    return 0


def fold_repeats(
    messages: list[Message], keep_recent: int, outcomes: ToolOutcomes | None = None
) -> list[Message]:
    """RepeatedToolResults.Fold: only adjacent, unambiguous repeats, outside the recent window."""
    keep_from = _recent_from(messages, keep_recent)
    copy: list[Message] | None = None
    for i in range(1, len(messages)):
        if not (i < keep_from and i + 2 < len(messages)):
            break
        result = _single_result(messages[i], outcomes)
        if result is None:
            continue
        call = _single_call(messages[i - 1], result)
        output = _single_result(messages[i + 2], outcomes)
        if call is None or output is None:
            continue
        following = _single_call(messages[i + 1], output)
        if following is None or following.call_id == call.call_id or following.name != call.name:
            continue
        text = result_text(tool_result(result, outcomes)[0])
        if (
            len(text.encode()) < _REPEAT_MINIMUM
            or _arguments_text(call) != _arguments_text(following)
            or text != result_text(tool_result(output, outcomes)[0])
        ):
            continue
        if copy is None:
            copy = list(messages)
        copy[i] = _copy(messages[i], [_result(result, _REPEATED)])
    return messages if copy is None else copy


# ------------------------------------------------------------------------------- fit


def _is_reference(message: Message) -> bool:
    return bool((message.additional_properties or {}).get(REFERENCE_PROPERTY))


def _part(message: Message) -> ContextPart:
    part = (message.additional_properties or {}).get(PART_PROPERTY)
    if part:
        return cast("ContextPart", part)
    return "instructions" if message.role in {"system", "developer"} else "messages"


def _is_person(message: Message) -> bool:
    return message.role == "user" and not _is_reference(message)


def _shorten_result(content: Content) -> Content:
    if content.type != "function_result":
        return content
    length = _result_length(content.result)
    if length <= 100:
        return content
    return _result(content, f"[A result of {length} characters was left out to make room.]")


_NOTICE_MESSAGE = Message(role="user", contents=[Content.from_text(_NOTICE)])
_NOTICE_TOKENS = message_tokens(_NOTICE_MESSAGE)


def fit(
    messages: list[Message],
    estimates: list[int],
    raw: int,
    *,
    model: str,
    context: int,
    reserve: int,
    keep_recent: int,
    calibrated: float,
) -> tuple[list[Message], int]:
    """RequestCompaction.FitAndEstimate: the request as it fits, and its raw estimate.

    ``estimates`` holds each message's estimate, so nothing is scanned twice.
    """
    target = max(1, context - reserve) / calibrated
    if raw <= target:
        return messages, raw
    shaped = list(messages)
    sizes = list(estimates)
    count = len(shaped)
    first = next((i for i, m in enumerate(shaped) if _is_person(m)), -1)
    last = next((i for i in range(count - 1, -1, -1) if _is_person(shaped[i])), -1)
    keep_from = _recent_from(shaped, keep_recent)
    # The recent window can start in the middle of a parallel tool exchange.
    while keep_from > 0 and shaped[keep_from].role == "tool":
        keep_from -= 1
    retained = [True] * count
    remaining = raw + _NOTICE_TOKENS

    i = 0
    while i < keep_from and remaining > target:
        message = shaped[i]
        if message.role == "tool":
            smaller = _copy(message, [_shorten_result(c) for c in message.contents])
            size = message_tokens(smaller)
            remaining += size - sizes[i]
            shaped[i], sizes[i] = smaller, size
        i += 1

    i = 0
    while i < keep_from and remaining > target:
        message = shaped[i]
        if message.role == "assistant" and any(
            c.type == "text_reasoning" for c in message.contents
        ):
            kept = [c for c in message.contents if c.type != "text_reasoning"]
            smaller = _copy(message, kept)
            size = message_tokens(smaller)
            remaining += size - sizes[i]
            shaped[i], sizes[i] = smaller, size
            if not kept:
                retained[i] = False
                remaining -= size
        i += 1

    start = 0
    while start < keep_from and remaining > target:
        end = start + 1
        while end < count and shaped[end].role == "tool":
            end += 1
        if (
            end <= keep_from
            and start not in (first, last)
            and shaped[start].role in {"assistant", "user"}
            and not _is_reference(shaped[start])
        ):
            for index in range(start, end):
                if retained[index]:
                    retained[index] = False
                    remaining -= sizes[index]
        start = end

    changed = remaining < raw
    compacted = remaining if changed else raw
    estimate = math.ceil(compacted * calibrated)
    if estimate > context:
        raise ContextTooLong(too_long_message(model, estimate, context))
    if not changed:
        return messages, raw
    kept_messages = [m for index, m in enumerate(shaped) if retained[index]]
    leading = 0
    while leading < len(kept_messages) and kept_messages[leading].role in {"system", "developer"}:
        leading += 1
    kept_messages.insert(leading, _NOTICE_MESSAGE)
    return kept_messages, compacted


# -------------------------------------------------------------------------- middleware


@dataclass(frozen=True, slots=True)
class StepEstimate:
    """What the last model call was estimated to read, and whether its request was shortened."""

    tokens: int
    shortened: bool
    raw: int
    # The raw estimate of each part of the request.
    parts: Mapping[ContextPart, int]


@dataclass(frozen=True, slots=True)
class RunBudget:
    calls: int
    steps: int
    tokens: int
    token_limit: int
    unmetered: int
    unmetered_limit: int

    @property
    def final(self) -> bool:
        return self.steps != UNLIMITED and self.steps - self.calls == 1

    def notice(self, estimated_input: int) -> str:
        remaining = [
            f"{name}: {cap - used} of {cap}"
            for name, used, cap in (
                ("model turns", self.calls, self.steps),
                ("input + output tokens", self.tokens, self.token_limit),
            )
            if cap != UNLIMITED
        ]
        # This allowance only applies if a provider omits usage. Avoid adding a system
        # message to ordinary unlimited runs before that happens.
        if self.unmetered_limit != UNLIMITED and (self.unmetered or self.unmetered_limit == 1):
            left = self.unmetered_limit - self.unmetered
            remaining.append(f"calls without usage reports: {left} of {self.unmetered_limit}")
        if not remaining:
            return ""
        counts = ", ".join(remaining)
        low_tokens = (
            self.token_limit != UNLIMITED and self.token_limit - self.tokens <= 2 * estimated_input
        )
        last_unmetered = self.unmetered > 0 and self.unmetered_limit - self.unmetered == 1
        if self.final or low_tokens or last_unmetered:
            action = "Answer now without tools. Summarize progress and any unfinished work."
        else:
            action = "Reserve a turn and enough tokens for your final answer."
        return f"Run budget remaining before this call (including it): {counts}. {action}"


class RequestShaper(ChatMiddleware):
    """Shapes every model call of one run: spill, lookup, fold, estimate and fit."""

    def __init__(
        self,
        options: FitOptions,
        *,
        model: str,
        lookup: ToolLookup | None = None,
        too_long: Callable[[str], Exception] | None = None,
        refusals: tuple[type[BaseException], ...] = (),
        outcomes: ToolOutcomes | None = None,
        estimated: Callable[[int, bool], None] | None = None,
        budget: Callable[[], RunBudget | None] | None = None,
    ) -> None:
        self.options = options
        self.budget = budget
        # Told each call's estimate as it is made, before the call: the step that begins
        # before the call (RunSession.BeginStep) carries it, whatever the call writes first.
        self.estimated = estimated
        # Whether each of the run's own results failed, as its gate recorded it.
        self.outcomes = outcomes
        # What the provider raises when it says a request is longer than the model reads.
        self.refusals = refusals
        self.model = model
        self.lookup = lookup
        self.too_long = too_long
        self.calibration = 1.0
        self.cache_observed: bool | None = None
        # What each model call was given, in order; read by the runtime for step.started.
        self.estimates: list[StepEstimate] = []
        # Each original message's outgoing copy, kept so it is decided once (prompt cache).
        self._shaped: dict[int, tuple[Message, Message]] = {}
        self._sizes: dict[int, tuple[Message, int]] = {}
        self._tools: tuple[tuple[int, ...], int] | None = None

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        # Runs after the history middleware loaded the whole request, so it sees every message.
        # The originals are put back afterwards: history persists what the run said, not this.
        original = context.messages
        context.messages = [self._shape(message) for message in context.messages]
        options = dict(context.options or {})
        tools = list(options.get("tools") or [])
        live = self.budget() if self.budget else None
        if live and live.final:
            tools = []
            options["tools"] = tools
            options.pop("tool_choice", None)
            context.options = options
        if self.lookup is not None and any(
            self.lookup.holds(getattr(t, "name", None)) for t in tools
        ):
            tools = [t for t in tools if not self.lookup.holds(getattr(t, "name", None))]
            options["tools"] = tools
            context.options = options
        shaped = list(context.messages)
        messages = (
            fold_repeats(shaped, self.options.keep_recent, self.outcomes)
            if self.cache_observed is False
            else shaped
        )
        # Spilled results are not a shortened request: only folding and fitting are.
        changed = any(a is not b for a, b in zip(shaped, messages, strict=True))

        estimates = [self._size(message) for message in messages]
        # Only this outgoing copy sees the frames. Keep them out of history and the size cache.
        pictures = self.outcomes.take_pictures() if self.outcomes else {}
        if pictures:
            frames = [
                Content.from_data(*pictures.pop(part.call_id))
                for message in messages
                for part in message.contents
                if part.type == "function_result" and part.call_id and part.call_id in pictures
            ]
            if frames:
                attachment = Message(role="user", contents=frames)
                messages = [*messages, attachment]
                estimates.append(message_tokens(attachment))
        tool_size = self._tool_size(tools)
        instructions = text_tokens(len(str(options.get("instructions") or "")))
        raw = sum(estimates) + tool_size + instructions
        # Keep changing counts off the cached prefix and out of the stored conversation.
        notice = live.notice(math.ceil(self.calibration * raw)) if live else ""
        if notice:
            reminder = Message(role="system", contents=[Content.from_text(notice)])
            raw += message_tokens(reminder)
        reserve = _int(options.get("max_tokens")) or self.options.output_tokens or _DEFAULT_RESERVE

        def prepare(refused: int | None) -> int:
            """MeteredModelClient.Prepare: fit to the context, or to 0.8 of a refused request."""
            limit = self.options.context_tokens or 0
            given, given_raw = messages, raw
            budget = 0
            if refused is not None or limit > 0:
                budget = max(1, int(refused * 0.8)) if refused is not None else limit
                if limit > 0:
                    budget = min(limit, budget)
                try:
                    given, given_raw = fit(
                        messages,
                        estimates,
                        raw,
                        model=self.model,
                        context=budget,
                        reserve=reserve,
                        keep_recent=self.options.keep_recent,
                        calibrated=self.calibration,
                    )
                except ContextTooLong as error:
                    raise self._too_long(str(error)) from None
            context.messages = given
            if notice:
                # Keep the last input last and never split parallel results from their calls.
                at = max(0, len(given) - 1)
                while at > 0 and given[at].role == "tool":
                    at -= 1
                context.messages = [*given[:at], reminder, *given[at:]]
            estimate = math.ceil(self.calibration * given_raw)
            shortened = changed or given is not messages
            parts = self._parts(context.messages, tool_size, instructions)
            self.estimates.append(StepEstimate(estimate, shortened, given_raw, parts))
            if self.estimated is not None:
                self.estimated(estimate, shortened)
            return budget

        budget = prepare(None)
        try:
            try:
                await call_next()
            except self.refusals:
                # The provider said the request is too long: one shorter try, as the engine does.
                refused = self.estimates[-1].tokens
                budget = prepare(refused)
                try:
                    await call_next()
                except self.refusals:
                    raise self._too_long(
                        too_long_message(self.model, self.estimates[-1].tokens, budget)
                    ) from None
            if context.stream and isinstance(context.result, ResponseStream):
                context.result = self._retrying(context, call_next, context.result, prepare, budget)
        finally:
            context.messages = original

    def _retrying(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
        first: ResponseStream[ChatResponseUpdate, ChatResponse],
        prepare: Callable[[int | None], int],
        budget: int,
    ) -> ResponseStream[ChatResponseUpdate, ChatResponse]:
        """The stream, tried once more on a shorter request when the provider refuses it as too
        long before it gave anything (MeteredModelClient.GetStreamingResponse)."""
        if not self.refusals:
            return first
        current = first
        original = context.messages

        async def updates() -> AsyncIterator[ChatResponseUpdate]:
            nonlocal current, budget
            emitted = False
            retried = False
            while True:
                try:
                    async for update in current:
                        emitted = True
                        yield update
                    return
                except self.refusals:
                    if retried or emitted:
                        raise self._too_long(
                            too_long_message(self.model, self.estimates[-1].tokens, budget)
                        ) from None
                    retried = True
                # The hooks are already on this stream; the retry only replaces its source.
                budget = prepare(self.estimates[-1].tokens)
                try:
                    await call_next()
                    retry = context.result
                finally:
                    context.messages = original
                    context.result = wrapper
                if not isinstance(retry, ResponseStream):
                    raise TypeError("A streaming call must return a stream.")
                current = retry

        async def final(_: Sequence[ChatResponseUpdate]) -> ChatResponse:
            return await current.get_final_response()

        wrapper: ResponseStream[ChatResponseUpdate, ChatResponse] = ResponseStream(
            updates(), finalizer=final
        )
        return wrapper

    def _too_long(self, message: str) -> Exception:
        return self.too_long(message) if self.too_long else ContextTooLong(message)

    def _shape(self, message: Message) -> Message:
        """The message as the model reads it, decided once per message."""
        known = self._shaped.get(id(message))
        if known is not None and known[0] is message:
            return known[1]
        properties = message.additional_properties or {}
        run = properties.get(RUN_PROPERTY)
        shaped = (
            spill(message, self.options.spill_characters, self.outcomes)
            if run is None or run == self.options.run_id
            else shorten_earlier(message, self.options.earlier_characters, self.outcomes)
        )
        if self.lookup is not None and any(
            c.type == "function_call" and self.lookup.holds(c.name) for c in shaped.contents
        ):
            shaped = _copy(
                shaped,
                [
                    Content.from_function_call(
                        c.call_id or "",
                        USE_NAME,
                        arguments=ToolLookup.disguise(c.name or "", c.arguments),
                    )
                    if c.type == "function_call" and self.lookup.holds(c.name)
                    else c
                    for c in shaped.contents
                ],
            )
        self._shaped[id(message)] = (message, shaped)
        return shaped

    def _size(self, message: Message) -> int:
        known = self._sizes.get(id(message))
        if known is not None and known[0] is message:
            return known[1]
        size = message_tokens(message)
        self._sizes[id(message)] = (message, size)
        return size

    def _parts(
        self, messages: Sequence[Message], tools: int, instructions: int
    ) -> dict[ContextPart, int]:
        parts: dict[ContextPart, int] = {"tools": tools, "instructions": instructions}
        for message in messages:
            part = _part(message)
            known = self._sizes.get(id(message))
            size = known[1] if known and known[0] is message else message_tokens(message)
            parts[part] = parts.get(part, 0) + size
        return parts

    def context_use(self, input_tokens: int) -> ContextUse | None:
        """What the last call's reported input was made of."""
        if input_tokens <= 0 or not self.estimates:
            return None
        parts = shared_out(self.estimates[-1].parts, input_tokens)
        return ContextUse(input_tokens, self.options.context_tokens, parts)

    def _tool_size(self, tools: Sequence[object]) -> int:
        key = tuple(id(tool) for tool in tools)
        if self._tools is None or self._tools[0] != key:
            self._tools = (key, tool_tokens(tools))
        return self._tools[1]

    @property
    def resolver(self) -> "CallResolver":
        """The part that reads the model's reply; it must run before the tool-call sanitizer."""
        return CallResolver(self)

    def _update(self, update: ChatResponseUpdate) -> ChatResponseUpdate:
        self._resolve(update.contents)
        raw = self.estimates[-1].raw if self.estimates else 0
        self._observe(update.contents, raw)
        return update

    def _resolve(self, contents: Sequence[Content]) -> None:
        """A valid tools_use call becomes the real tool's call, with the same id."""
        if self.lookup is None:
            return
        for content in contents:
            if content.type != "function_call" or content.name != USE_NAME:
                continue
            real = self.lookup.resolve(content.arguments)
            if real is not None:
                content.name, content.arguments = real

    def _observe(self, contents: Sequence[Content], raw: int) -> None:
        for content in contents:
            if content.type != "usage" or content.usage_details is None:
                continue
            usage: Mapping[str, Any] = content.usage_details
            cached = (usage.get("cache_read_input_token_count") or 0) + (
                usage.get("cache_creation_input_token_count") or 0
            )
            # Moving the recent window would invalidate a cached prefix on every call.
            if cached > 0:
                self.cache_observed = True
            measured = usage.get("input_token_count") or 0
            if measured > 0:
                if self.cache_observed is None:
                    self.cache_observed = False
                self.calibration = calibration(measured, raw)


class CallResolver(ChatMiddleware):
    """Turns a valid tools_use call into the real call and learns from the reported usage.

    Agent-level, ahead of the sanitizer and the gate, so they and every event see the real tool.
    """

    def __init__(self, shaper: RequestShaper) -> None:
        self.shaper = shaper

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        context.stream_transform_hooks.append(self.shaper._update)
        await call_next()
        if not context.stream and isinstance(context.result, ChatResponse):
            raw = self.shaper.estimates[-1].raw if self.shaper.estimates else 0
            for message in context.result.messages:
                self.shaper._resolve(message.contents)
                self.shaper._observe(message.contents, raw)


class ShaperProvider(ContextProvider):
    """Adds the shaper for one run where it sees the loaded history (provider middleware)."""

    def __init__(self, shaper: RequestShaper) -> None:
        super().__init__("drover_request_shaper")
        self.shaper = shaper

    async def before_run(
        self,
        *,
        agent: SupportsAgentRun,
        session: AgentSession,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        del agent, session, state
        context.extend_middleware(self.source_id, [self.shaper])


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
