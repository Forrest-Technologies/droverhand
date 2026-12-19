"""The chat clients of a connection each person signs in to (RenewingChatClient).

Before every model call the client asks its token for the person's credential, which renews the
access token only when it runs out soon: a token far from its end costs no database read and no
lock. A call the provider refuses with 401 is handed back to the token once (Recover). A sign-in
with no end is then over; one with an end is renewed and the call is sent again, as long as no
reply has reached the run yet.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol

from agent_framework import ChatResponse, ChatResponseUpdate, Message, ResponseStream

from drover.providers.failures import ProviderError, ProviderFailure
from drover.providers.fixed import OpenAIResponsesClient
from drover.providers.openai_compatible import OpenAICompatibleChatClient


class SignedInToken(Protocol):
    @property
    def ends(self) -> bool:
        """Whether the access token has an end (ModelCredential.ExpiresAt is not null)."""
        ...

    async def ready(self) -> str:
        """The token for this call, renewed first when it runs out soon (ModelCredentials.Ready)."""
        ...

    async def recover(self, rejected: str) -> str | None:
        """A renewed token after the provider refused `rejected`, or None when there is none.

        Raises SignInEndedError when the refusal means the sign-in is over.
        """
        ...


def authentication_rejection(error: BaseException) -> bool:
    """RenewingChatClient.IsAuthenticationRejection: InvalidKey with HTTP 401 only.

    A 403 is left alone: providers also answer it for a blocked request.
    """
    if isinstance(error, ProviderFailure):
        return error.kind == "invalid_key" and error.status == 401
    # The Responses client still raises the bare status sentence (providers/fixed.py _success).
    return (
        isinstance(error, ProviderError) and str(error) == "Provider request failed with HTTP 401."
    )


type _Complete = Callable[[], Awaitable[ChatResponse[Any]]]
type _Stream = Callable[[], AsyncIterator[ChatResponseUpdate]]


async def _complete(token: SignedInToken, use: Callable[[str], None], call: _Complete) -> Any:
    value = await token.ready()
    use(value)
    try:
        return await call()
    except ProviderError as failure:
        if not authentication_rejection(failure):
            raise
        renewed = await token.recover(value)
        if renewed is None:
            raise
    use(renewed)
    return await call()


async def _stream(
    token: SignedInToken, use: Callable[[str], None], call: _Stream
) -> AsyncIterator[ChatResponseUpdate]:
    value = await token.ready()
    retried = False
    while True:
        use(value)
        emitted = False
        try:
            async for update in call():
                emitted = True
                yield update
            return
        except ProviderError as failure:
            if not authentication_rejection(failure) or (token.ends and (emitted or retried)):
                raise
            renewed = await token.recover(value)
            if renewed is None:
                raise
        value = renewed
        retried = True


class RenewingCompatibleClient(OpenAICompatibleChatClient):
    """An OpenAI-compatible chat client that takes its key from a signed-in token per call."""

    def __init__(self, token: SignedInToken, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._token = token

    def _use(self, value: str) -> None:
        # Read when the request's headers are built, before the call's first await.
        self._api_key = value

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del kwargs
        if stream:
            return self._build_response_stream(
                _stream(self._token, self._use, lambda: self._stream(messages, options))
            )
        return _complete(self._token, self._use, lambda: self._complete(messages, options))


class RenewingResponsesClient(OpenAIResponsesClient):
    """A Responses client that takes its key from a signed-in token per call."""

    def __init__(self, token: SignedInToken, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._token = token

    def _use(self, value: str) -> None:
        self.api_key = value

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del kwargs
        if stream:
            return self._build_response_stream(
                _stream(self._token, self._use, lambda: self._stream(messages, options))
            )
        return _complete(self._token, self._use, lambda: self._complete(messages, options))
