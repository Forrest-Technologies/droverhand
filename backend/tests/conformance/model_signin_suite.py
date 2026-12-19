"""The model sign-in suites, written once and run over every Python sign-in kind.

Ports of tests/Drover.Adapters.Conformance/Models:

- ModelSignInConformance.cs (the browser return flow, and the pasted flow where claimed): BROWSER.
- ModelSignInPollConformance.cs (the flow by device code): POLL.
- ModelSignInByClientConformance.cs (the provider's own client runs the sign-in): BY_CLIENT, in part.

Python has no sign-in object per kind. A kind is the module functions of
drover/signins/protocols.py (begin_protocol, finish_protocol, refresh_protocol, revoke_protocol),
service.accepts_return for AcceptsRedirect and service._display_name for DisplayName; a rig puts
them behind the methods below. Where Python's shape differs from .NET's, the check holds the same
promise in Python's shape:

- ModelSignInRefusedException is ProviderError (Python has no separate refused type).
- A poll still waiting is PollPending, where .NET's Finish returns null; the rig's finish returns
  None for it.
- ModelSignInReturn.ToString hiding a paste has no Python type to check: a paste is a plain str.

Not ported, because Python keeps these steps inside SignInService (tenant scope, membership check,
stored credentials) and has no by-client sign-in object to call; porting them needs that object
(an API change):

- ByClient: the step's wait and code, and the token set built from the profile
  (A_pasted_code_reaches_the_client_once_and_the_token_set_holds_only_the_profile is ported for
  what reaches the client only); Finishing_removes_the_profile_of_the_sign_in_it_replaces;
  An_attempt_that_is_not_finished_leaves_the_earlier_sign_in_alone;
  Renewing_asks_nothing_and_keeps_the_token_set and
  A_token_set_kept_before_the_client_ran_the_sign_in_ends_when_renewed (Python never renews the
  runner kind; load_signed_in_provider ends a set with no profile);
  Signing_out_a_token_set_kept_before_the_client_ran_the_sign_in_asks_nothing;
  A_token_set_and_a_paste_print_nothing_secret (the token set is OAuthTokens, checked by the other
  two suites).
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import traceback
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import pytest

from drover.providers.failures import ProviderError
from drover.signins.protocols import (
    OAuthTokens,
    ProtocolAttempt,
    ProtocolStep,
    SignInEndedError,
    SignInKind,
)


class Answer(StrEnum):
    """SignInServerAnswer: how the provider's server answers a refresh."""

    RENEWED = "renewed"
    ENDED = "ended"
    SERVER_ERROR = "server_error"
    UNREACHABLE = "unreachable"


@dataclass(frozen=True, slots=True)
class TokenRequest:
    """SignInTokenRequest: one request that reached the provider's token address."""

    grant: str
    code: str | None = field(default=None, repr=False)
    verifier: str | None = field(default=None, repr=False)
    refresh_token: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ClientRequest:
    """ClientSignInRequest: one request that reached the service running the provider's client."""

    action: str
    profile: str | None = None
    code: str | None = field(default=None, repr=False)


class SignInUnderTest(Protocol):
    """A kind's sign-in, as a rig puts Python's module functions behind it."""

    kind: SignInKind

    def display_name(self) -> str: ...

    def accepts(self, redirect_uri: str | None) -> bool: ...

    async def begin(self, attempt: ProtocolAttempt) -> ProtocolStep: ...

    async def finish(self, attempt: ProtocolAttempt, answer: str) -> OAuthTokens | None: ...

    async def refresh(self, tokens: OAuthTokens) -> OAuthTokens: ...

    async def revoke(self, tokens: OAuthTokens) -> None: ...


@dataclass(frozen=True, slots=True)
class SignInRig:
    """SignInRig: approval and refusal are what the device receives for an attempt's state."""

    sign_in: SignInUnderTest
    redirect_uri: str
    approval: Callable[[str], str]
    refusal: Callable[[str], str]
    received: Callable[[], list[TokenRequest]]
    kept: dict[str, str] = field(default_factory=dict)
    pasted_approval: Callable[[str], str] | None = None


@dataclass(frozen=True, slots=True)
class PollRig:
    """SignInPollRig."""

    sign_in: SignInUnderTest
    approve: Callable[[], None]
    refuse: Callable[[], None]
    received: Callable[[], list[TokenRequest]]


@dataclass(frozen=True, slots=True)
class ClientRig:
    """ClientSignInRig, with the runner functions of drover/signins/service.py."""

    kind: str
    display_name: Callable[[], str]
    accepts: Callable[[str | None], bool]
    begin: Callable[[], Awaitable[tuple[str, str]]]
    finish: Callable[[str, str], Awaitable[None]]
    remove: Callable[[str], Awaitable[None]]
    received: Callable[[], list[ClientRequest]]
    accepted_code: str
    refused_code: str


type MakeRig[R] = Callable[[Answer, str | None], AbstractAsyncContextManager[R]]


@dataclass(frozen=True, slots=True)
class SignInClaims:
    """What a kind claims. ``refreshes_tokens`` is RefreshesTokens; ``ended_answers`` is
    EndedAnswers, every answer the provider gives for "the sign-in is over"; ``pastes`` is a rig
    that gives PastedApproval."""

    refreshes_tokens: bool = True
    ended_answers: tuple[str, ...] = ()
    pastes: bool = False


# Helpers


def _random() -> str:
    return secrets.token_urlsafe(32)


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _query(address: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(address).query, keep_blank_values=True))


def _attempt(kind: SignInKind, redirect_uri: str | None, kept: dict[str, str]) -> ProtocolAttempt:
    return ProtocolAttempt(kind, redirect_uri, _random(), _random(), _random(), dict(kept))


def _with_port(address: str, port: int) -> str:
    parts = urlsplit(address)
    return urlunsplit(parts._replace(netloc=f"{parts.hostname}:{port}"))


def _with_path(address: str, path: str) -> str:
    return urlunsplit(urlsplit(address)._replace(path=path))


def _with_host(address: str, host: str) -> str:
    parts = urlsplit(address)
    return urlunsplit(parts._replace(netloc=f"{host}:{parts.port}"))


def _names_no_token(failure: BaseException, tokens: OAuthTokens) -> None:
    printed = "".join(traceback.format_exception(failure))
    assert tokens.access_token not in printed
    assert (tokens.refresh_token or tokens.access_token) not in printed


async def _browser_signed_in(rig: SignInRig) -> OAuthTokens:
    attempt = _attempt(rig.sign_in.kind, rig.redirect_uri, rig.kept)
    await rig.sign_in.begin(attempt)
    tokens = await rig.sign_in.finish(attempt, rig.approval(attempt.state))
    assert tokens is not None, "The approval gave no token set."
    return tokens


async def _begun(rig: PollRig) -> ProtocolAttempt:
    attempt = _attempt(rig.sign_in.kind, None, {})
    step = await rig.sign_in.begin(attempt)
    return ProtocolAttempt(
        attempt.kind,
        None,
        attempt.state,
        attempt.nonce,
        attempt.verifier,
        dict(step.kept),
    )


async def _poll_signed_in(rig: PollRig) -> OAuthTokens:
    attempt = await _begun(rig)
    rig.approve()
    tokens = await rig.sign_in.finish(attempt, "")
    assert tokens is not None, "The approval gave no token set."
    return tokens


# ModelSignInConformance


async def the_sign_in_has_a_kind_and_a_name(make: MakeRig[SignInRig], _: SignInClaims) -> None:
    async with make(Answer.RENEWED, None) as rig:
        assert rig.sign_in.kind.strip()
        assert rig.sign_in.display_name().strip()


async def the_configured_return_address_is_accepted_on_any_port_and_another_address_is_not(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        configured = rig.redirect_uri
        port = urlsplit(configured).port
        other_port = _with_port(configured, 50124 if port == 50123 else 50123)

        assert rig.sign_in.accepts(configured)
        assert rig.sign_in.accepts(other_port)
        assert not rig.sign_in.accepts(_with_path(configured, "/elsewhere"))
        assert not rig.sign_in.accepts(_with_host(configured, "attacker.example.test"))


async def the_address_carries_a_pkce_challenge_and_the_attempts_own_state(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        first = _attempt(rig.sign_in.kind, rig.redirect_uri, rig.kept)
        second = _attempt(rig.sign_in.kind, rig.redirect_uri, rig.kept)

        first_step = await rig.sign_in.begin(first)
        second_step = await rig.sign_in.begin(second)

        assert urlsplit(first_step.address).scheme == "https"
        assert first_step.wait == "return"
        query = _query(first_step.address)
        assert query["code_challenge_method"] == "S256"
        assert query["code_challenge"] == _challenge(first.verifier)
        assert query["state"] == first.state
        assert _query(second_step.address)["state"] == second.state != first.state


async def an_approval_is_exchanged_once_with_the_verifier_for_a_token_set(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        attempt = _attempt(rig.sign_in.kind, rig.redirect_uri, rig.kept)
        await rig.sign_in.begin(attempt)

        tokens = await rig.sign_in.finish(attempt, rig.approval(attempt.state))

        assert tokens is not None
        assert tokens.access_token.strip()
        [exchange] = rig.received()
        assert exchange.grant == "authorization_code"
        assert exchange.verifier == attempt.verifier


async def _refused_return(rig: SignInRig, answer: Callable[[ProtocolAttempt], str]) -> None:
    attempt = _attempt(rig.sign_in.kind, rig.redirect_uri, rig.kept)
    await rig.sign_in.begin(attempt)

    with pytest.raises(ProviderError):
        await rig.sign_in.finish(attempt, answer(attempt))
    assert rig.received() == []


async def a_return_with_another_attempts_state_is_refused_and_nothing_is_exchanged(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        await _refused_return(rig, lambda _: rig.approval(_random()))


async def a_refused_consent_ends_the_attempt_and_nothing_is_exchanged(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        await _refused_return(rig, lambda attempt: rig.refusal(attempt.state))


async def a_return_that_is_not_a_query_string_is_refused_and_nothing_is_exchanged(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        await _refused_return(rig, lambda _: "")


async def a_device_that_cannot_listen_pastes_and_its_address_carries_a_pkce_challenge_and_its_own_state(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        attempt = _attempt(rig.sign_in.kind, None, rig.kept)

        assert rig.sign_in.accepts(None)
        step = await rig.sign_in.begin(attempt)

        assert urlsplit(step.address).scheme == "https"
        assert step.wait == "paste"  # type: ignore[comparison-overlap]
        query = _query(step.address)
        assert query["code_challenge_method"] == "S256"
        assert query["code_challenge"] == _challenge(attempt.verifier)
        assert query["state"] == attempt.state


async def a_pasted_approval_is_exchanged_once_with_the_verifier_for_a_token_set(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        assert rig.pasted_approval is not None
        attempt = _attempt(rig.sign_in.kind, None, rig.kept)
        await rig.sign_in.begin(attempt)

        tokens = await rig.sign_in.finish(attempt, rig.pasted_approval(attempt.state))

        assert tokens is not None
        [exchange] = rig.received()
        assert exchange.grant == "authorization_code"
        assert exchange.verifier == attempt.verifier


async def a_pasted_code_of_another_attempt_or_nothing_pasted_is_refused_and_nothing_is_exchanged(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        pasted = rig.pasted_approval
        assert pasted is not None
        attempt = _attempt(rig.sign_in.kind, None, rig.kept)
        await rig.sign_in.begin(attempt)

        with pytest.raises(ProviderError):
            await rig.sign_in.finish(attempt, pasted(_random()))
        with pytest.raises(ProviderError):
            await rig.sign_in.finish(attempt, "  ")
        assert rig.received() == []


async def a_refresh_returns_a_new_token_set_and_never_sends_a_refresh_token_twice(
    make: MakeRig[SignInRig], claims: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        first = await _browser_signed_in(rig)

        if not claims.refreshes_tokens:
            assert await rig.sign_in.refresh(first) is first
            assert [request.grant for request in rig.received()] == ["authorization_code"], (
                "a refresh of a key asks the provider nothing"
            )
            return

        second = await rig.sign_in.refresh(first)
        third = await rig.sign_in.refresh(second)

        assert second.access_token != first.access_token
        assert third.access_token != second.access_token
        sent = [r.refresh_token for r in rig.received() if r.grant == "refresh_token"]
        assert len(sent) == 2
        assert len(set(sent)) == 2
        assert None not in sent


async def every_answer_that_the_sign_in_is_over_ends_it(
    make: MakeRig[SignInRig], claims: SignInClaims
) -> None:
    for ended in claims.ended_answers:
        async with make(Answer.ENDED, ended) as rig:
            tokens = await _browser_signed_in(rig)

            with pytest.raises(SignInEndedError) as raised:
                await rig.sign_in.refresh(tokens)

            assert tokens.access_token not in str(raised.value), ended
            assert (tokens.refresh_token or tokens.access_token) not in str(raised.value), ended


async def _may_pass(make: MakeRig[SignInRig], claims: SignInClaims, answer: Answer) -> None:
    async with make(answer, None) as rig:
        tokens = await _browser_signed_in(rig)

        if not claims.refreshes_tokens:
            assert await rig.sign_in.refresh(tokens) is tokens, "a key has nothing to fail to renew"
            return

        with pytest.raises(Exception) as raised:  # any failure but an ended one
            await rig.sign_in.refresh(tokens)

        assert not isinstance(raised.value, SignInEndedError)
        _names_no_token(raised.value, tokens)


async def a_server_error_does_not_end_the_sign_in_and_names_no_token(
    make: MakeRig[SignInRig], claims: SignInClaims
) -> None:
    await _may_pass(make, claims, Answer.SERVER_ERROR)


async def an_unreachable_provider_does_not_end_the_sign_in_and_names_no_token(
    make: MakeRig[SignInRig], claims: SignInClaims
) -> None:
    await _may_pass(make, claims, Answer.UNREACHABLE)


async def a_token_set_prints_nothing_of_its_tokens(
    make: MakeRig[SignInRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        tokens = await _browser_signed_in(rig)

        assert tokens.access_token not in repr(tokens)
        assert (tokens.refresh_token or tokens.access_token) not in f"{tokens}"


async def signing_out_is_accepted(make: MakeRig[SignInRig], _: SignInClaims) -> None:
    async with make(Answer.RENEWED, None) as rig:
        tokens = await _browser_signed_in(rig)

        await rig.sign_in.revoke(tokens)


type BrowserCheck = Callable[[MakeRig[SignInRig], SignInClaims], Awaitable[None]]

# Each scenario, and the claim that gates it (None: every kind is asked).
BROWSER: dict[str, tuple[BrowserCheck, str | None]] = {
    "the_sign_in_has_a_kind_and_a_name": (the_sign_in_has_a_kind_and_a_name, None),
    "the_configured_return_address_is_accepted_on_any_port_and_another_address_is_not": (
        the_configured_return_address_is_accepted_on_any_port_and_another_address_is_not,
        None,
    ),
    "the_address_carries_a_pkce_challenge_and_the_attempts_own_state": (
        the_address_carries_a_pkce_challenge_and_the_attempts_own_state,
        None,
    ),
    "an_approval_is_exchanged_once_with_the_verifier_for_a_token_set": (
        an_approval_is_exchanged_once_with_the_verifier_for_a_token_set,
        None,
    ),
    "a_return_with_another_attempts_state_is_refused_and_nothing_is_exchanged": (
        a_return_with_another_attempts_state_is_refused_and_nothing_is_exchanged,
        None,
    ),
    "a_refused_consent_ends_the_attempt_and_nothing_is_exchanged": (
        a_refused_consent_ends_the_attempt_and_nothing_is_exchanged,
        None,
    ),
    "a_return_that_is_not_a_query_string_is_refused_and_nothing_is_exchanged": (
        a_return_that_is_not_a_query_string_is_refused_and_nothing_is_exchanged,
        None,
    ),
    "a_device_that_cannot_listen_pastes_and_its_address_carries_a_pkce_challenge_and_its_own_state": (
        a_device_that_cannot_listen_pastes_and_its_address_carries_a_pkce_challenge_and_its_own_state,
        "pastes",
    ),
    "a_pasted_approval_is_exchanged_once_with_the_verifier_for_a_token_set": (
        a_pasted_approval_is_exchanged_once_with_the_verifier_for_a_token_set,
        "pastes",
    ),
    "a_pasted_code_of_another_attempt_or_nothing_pasted_is_refused_and_nothing_is_exchanged": (
        a_pasted_code_of_another_attempt_or_nothing_pasted_is_refused_and_nothing_is_exchanged,
        "pastes",
    ),
    "a_refresh_returns_a_new_token_set_and_never_sends_a_refresh_token_twice": (
        a_refresh_returns_a_new_token_set_and_never_sends_a_refresh_token_twice,
        None,
    ),
    "every_answer_that_the_sign_in_is_over_ends_it": (
        every_answer_that_the_sign_in_is_over_ends_it,
        "ended_answers",
    ),
    "a_server_error_does_not_end_the_sign_in_and_names_no_token": (
        a_server_error_does_not_end_the_sign_in_and_names_no_token,
        None,
    ),
    "an_unreachable_provider_does_not_end_the_sign_in_and_names_no_token": (
        an_unreachable_provider_does_not_end_the_sign_in_and_names_no_token,
        None,
    ),
    "a_token_set_prints_nothing_of_its_tokens": (a_token_set_prints_nothing_of_its_tokens, None),
    "signing_out_is_accepted": (signing_out_is_accepted, None),
}


# ModelSignInPollConformance


async def a_device_that_cannot_listen_is_accepted(make: MakeRig[PollRig], _: SignInClaims) -> None:
    async with make(Answer.RENEWED, None) as rig:
        assert rig.sign_in.accepts(None), "a poll needs no listener on the device"


async def the_start_names_a_code_an_https_page_an_interval_and_a_lifetime(
    make: MakeRig[PollRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        step = await rig.sign_in.begin(_attempt(rig.sign_in.kind, None, {}))

        assert step.wait == "poll"
        assert step.code is not None
        assert step.code.strip()
        assert urlsplit(step.address).scheme == "https"
        assert step.interval_seconds > 0
        assert 0 < step.lifetime_seconds <= 15 * 60


async def a_poll_is_nothing_while_the_person_has_not_approved(
    make: MakeRig[PollRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        attempt = await _begun(rig)

        tokens = await rig.sign_in.finish(attempt, "")

        assert tokens is None
        assert rig.received() == [], "nothing is exchanged before the person approves"


async def an_approval_is_exchanged_once_for_a_token_set(
    make: MakeRig[PollRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        tokens = await _poll_signed_in(rig)

        assert tokens.access_token.strip()
        assert tokens.refresh_token
        assert len(rig.received()) == 1


async def a_refusal_on_the_providers_page_ends_the_attempt_and_nothing_is_exchanged(
    make: MakeRig[PollRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        attempt = await _begun(rig)
        rig.refuse()

        with pytest.raises(ProviderError):
            await rig.sign_in.finish(attempt, "")
        assert rig.received() == []


async def a_polled_refresh_returns_a_new_token_set_and_never_sends_a_refresh_token_twice(
    make: MakeRig[PollRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        first = await _poll_signed_in(rig)

        second = await rig.sign_in.refresh(first)
        third = await rig.sign_in.refresh(second)

        assert second.access_token != first.access_token
        assert third.access_token != second.access_token
        sent = [r.refresh_token for r in rig.received() if r.refresh_token is not None]
        assert len(sent) == len(set(sent))


async def every_polled_answer_that_the_sign_in_is_over_ends_it(
    make: MakeRig[PollRig], claims: SignInClaims
) -> None:
    for ended in claims.ended_answers:
        async with make(Answer.ENDED, ended) as rig:
            tokens = await _poll_signed_in(rig)

            with pytest.raises(SignInEndedError) as raised:
                await rig.sign_in.refresh(tokens)

            assert tokens.access_token not in str(raised.value), ended
            assert (tokens.refresh_token or tokens.access_token) not in str(raised.value), ended


async def _poll_may_pass(make: MakeRig[PollRig], answer: Answer) -> None:
    async with make(answer, None) as rig:
        tokens = await _poll_signed_in(rig)

        with pytest.raises(Exception) as raised:  # any failure but an ended one
            await rig.sign_in.refresh(tokens)

        assert not isinstance(raised.value, SignInEndedError)
        _names_no_token(raised.value, tokens)


async def a_polled_server_error_does_not_end_the_sign_in_and_names_no_token(
    make: MakeRig[PollRig], _: SignInClaims
) -> None:
    await _poll_may_pass(make, Answer.SERVER_ERROR)


async def a_polled_unreachable_provider_does_not_end_the_sign_in_and_names_no_token(
    make: MakeRig[PollRig], _: SignInClaims
) -> None:
    await _poll_may_pass(make, Answer.UNREACHABLE)


async def a_polled_token_set_prints_nothing_of_its_tokens(
    make: MakeRig[PollRig], _: SignInClaims
) -> None:
    async with make(Answer.RENEWED, None) as rig:
        tokens = await _poll_signed_in(rig)

        assert tokens.access_token not in repr(tokens)
        assert (tokens.refresh_token or tokens.access_token) not in f"{tokens}"


async def signing_out_a_polled_sign_in_is_accepted(make: MakeRig[PollRig], _: SignInClaims) -> None:
    async with make(Answer.RENEWED, None) as rig:
        tokens = await _poll_signed_in(rig)

        await rig.sign_in.revoke(tokens)


type PollCheck = Callable[[MakeRig[PollRig], SignInClaims], Awaitable[None]]

POLL: dict[str, tuple[PollCheck, str | None]] = {
    "a_device_that_cannot_listen_is_accepted": (a_device_that_cannot_listen_is_accepted, None),
    "the_start_names_a_code_an_https_page_an_interval_and_a_lifetime": (
        the_start_names_a_code_an_https_page_an_interval_and_a_lifetime,
        None,
    ),
    "a_poll_is_nothing_while_the_person_has_not_approved": (
        a_poll_is_nothing_while_the_person_has_not_approved,
        None,
    ),
    "an_approval_is_exchanged_once_for_a_token_set": (
        an_approval_is_exchanged_once_for_a_token_set,
        None,
    ),
    "a_refusal_on_the_providers_page_ends_the_attempt_and_nothing_is_exchanged": (
        a_refusal_on_the_providers_page_ends_the_attempt_and_nothing_is_exchanged,
        None,
    ),
    "a_refresh_returns_a_new_token_set_and_never_sends_a_refresh_token_twice": (
        a_polled_refresh_returns_a_new_token_set_and_never_sends_a_refresh_token_twice,
        None,
    ),
    "every_answer_that_the_sign_in_is_over_ends_it": (
        every_polled_answer_that_the_sign_in_is_over_ends_it,
        "ended_answers",
    ),
    "a_server_error_does_not_end_the_sign_in_and_names_no_token": (
        a_polled_server_error_does_not_end_the_sign_in_and_names_no_token,
        None,
    ),
    "an_unreachable_provider_does_not_end_the_sign_in_and_names_no_token": (
        a_polled_unreachable_provider_does_not_end_the_sign_in_and_names_no_token,
        None,
    ),
    "a_token_set_prints_nothing_of_its_tokens": (
        a_polled_token_set_prints_nothing_of_its_tokens,
        None,
    ),
    "signing_out_is_accepted": (signing_out_a_polled_sign_in_is_accepted, None),
}


# ModelSignInByClientConformance

_LISTENER = "http://127.0.0.1:53692/callback"


async def the_kind_has_a_name_and_takes_a_device_with_or_without_a_listener(
    rig: ClientRig,
) -> None:
    assert rig.kind.strip()
    assert rig.display_name().strip()
    assert rig.accepts(None), "a device with no listener pastes the code"
    assert rig.accepts(_LISTENER), "a device that listens is sent to the same page"
    assert not rig.accepts("https://example.com/callback"), "only a loopback address listens"


async def every_device_pastes_the_code_from_an_https_page_the_client_made(rig: ClientRig) -> None:
    """The address and the start reaching the client once. The step's wait (paste) and its empty
    code are set by SignInService.begin, which is not ported."""
    profile, address = await rig.begin()

    assert urlsplit(address).scheme == "https"
    assert profile, "the attempt names the profile the client signs in"
    assert [request.action for request in rig.received()] == ["start"]


async def two_attempts_sign_in_two_profiles(rig: ClientRig) -> None:
    first, _ = await rig.begin()
    second, _ = await rig.begin()

    assert second != first


async def a_pasted_code_reaches_the_client_once(rig: ClientRig) -> None:
    profile, _ = await rig.begin()

    await rig.finish(profile, rig.accepted_code)

    [code] = [request for request in rig.received() if request.action == "code"]
    assert code.code == rig.accepted_code
    assert code.profile == profile


async def a_paste_that_is_not_a_whole_code_is_refused_without_reaching_the_client(
    rig: ClientRig,
) -> None:
    profile, _ = await rig.begin()

    for pasted in ("", "   ", "no-separator", "two words#here"):
        with pytest.raises(ProviderError):
            await rig.finish(profile, pasted)

    assert all(request.action != "code" for request in rig.received())


async def a_paste_far_longer_than_any_code_is_refused_without_reaching_the_client(
    rig: ClientRig,
) -> None:
    profile, _ = await rig.begin()

    with pytest.raises(ProviderError):
        await rig.finish(profile, f"{'a' * 8 * 1024}#b")

    assert all(request.action != "code" for request in rig.received())


async def a_code_the_client_refuses_is_refused_in_words_that_name_no_code(rig: ClientRig) -> None:
    profile, _ = await rig.begin()

    with pytest.raises(ProviderError) as raised:
        await rig.finish(profile, rig.refused_code)

    assert rig.refused_code not in "".join(traceback.format_exception(raised.value))


async def signing_out_removes_the_profile(rig: ClientRig) -> None:
    profile, _ = await rig.begin()
    await rig.finish(profile, rig.accepted_code)

    await rig.remove(profile)

    [removed] = [request for request in rig.received() if request.action == "remove"]
    assert removed.profile == profile


BY_CLIENT: dict[str, Callable[[ClientRig], Awaitable[None]]] = {
    check.__name__: check
    for check in (
        the_kind_has_a_name_and_takes_a_device_with_or_without_a_listener,
        every_device_pastes_the_code_from_an_https_page_the_client_made,
        two_attempts_sign_in_two_profiles,
        a_pasted_code_reaches_the_client_once,
        a_paste_that_is_not_a_whole_code_is_refused_without_reaching_the_client,
        a_paste_far_longer_than_any_code_is_refused_without_reaching_the_client,
        a_code_the_client_refuses_is_refused_in_words_that_name_no_code,
        signing_out_removes_the_profile,
    )
}


def _claimed(gate: str | None, claims: SignInClaims) -> bool:
    return gate is None or bool(getattr(claims, gate))


def browser_scenarios_for(claims: SignInClaims) -> list[str]:
    """The browser scenarios a kind with these claims is asked: a gated one only where claimed,
    as the .NET suite returns early where it is not."""
    return [name for name, (_, gate) in BROWSER.items() if _claimed(gate, claims)]


def poll_scenarios_for(claims: SignInClaims) -> list[str]:
    return [name for name, (_, gate) in POLL.items() if _claimed(gate, claims)]


__all__ = [
    "BROWSER",
    "BY_CLIENT",
    "POLL",
    "Answer",
    "ClientRequest",
    "ClientRig",
    "MakeRig",
    "PollRig",
    "SignInClaims",
    "SignInRig",
    "SignInUnderTest",
    "TokenRequest",
    "browser_scenarios_for",
    "poll_scenarios_for",
]
