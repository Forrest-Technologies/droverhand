"""How many searches may run at once, from the deployment policy."""

from uuid import uuid4

import pytest

from drover.http import Problem
from drover.policy import Policy
from drover.threads.search_limits import SearchLimiter, SearchLimits


def _limits(space: str = "{}", **rules: str) -> SearchLimits:
    return SearchLimits.resolve(Policy.resolve("self_hosted", rules), space)


def _refused(limiter: SearchLimiter, limits: SearchLimits, *key: object) -> bool:
    space, user = key
    try:
        with limiter.lease(space, user, limits):  # type: ignore[arg-type]
            return False
    except Problem as problem:
        assert problem.status == 429
        assert problem.title == (
            "Too many conversation searches are running right now. Try again in a moment."
        )
        return True


def test_enforces_max_concurrent_searches_per_space_from_policy() -> None:
    limits = _limits(MaxConcurrentSearchesPerSpace="1")
    limiter, space = SearchLimiter(), uuid4()
    with limiter.lease(space, uuid4(), limits):
        assert _refused(limiter, limits, space, uuid4())
        assert not _refused(limiter, limits, uuid4(), uuid4())
    assert not _refused(limiter, limits, space, uuid4())


def test_enforces_the_person_and_server_limits_from_policy() -> None:
    limits = _limits(MaxConcurrentSearchesPerUser="1", MaxConcurrentSearches="2")
    limiter, person = SearchLimiter(), uuid4()
    with limiter.lease(uuid4(), person, limits):
        assert _refused(limiter, limits, uuid4(), person)
        with limiter.lease(uuid4(), uuid4(), limits):
            assert _refused(limiter, limits, uuid4(), uuid4())


def test_defaults_raising_and_no_limit() -> None:
    limiter, space, person = SearchLimiter(), uuid4(), uuid4()
    with limiter.lease(space, person, _limits()), limiter.lease(space, person, _limits()):
        assert _refused(limiter, _limits(), space, person)
        assert not _refused(limiter, _limits(MaxConcurrentSearchesPerUser="3"), space, person)
        everything = _limits(
            MaxConcurrentSearchesPerUser="No limit",
            MaxConcurrentSearchesPerSpace="No limit",
            MaxConcurrentSearches="No limit",
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(limiter, "users", limiter.users + limiter.users)
            assert not _refused(limiter, everything, space, person)


def test_a_space_narrows_its_own_limits_and_never_raises_them() -> None:
    low = '{"max_concurrent_searches_per_space": 1, "max_concurrent_searches_per_user": 1}'
    high = '{"max_concurrent_searches_per_space": 99, "max_concurrent_searches_per_user": 99}'
    assert (_limits(low).per_space, _limits(low).per_user) == (1, 1)
    assert (_limits(high).per_space, _limits(high).per_user) == (4, 2)
    # One space has no say over the whole server.
    assert _limits('{"max_concurrent_searches": 1}').everywhere == 16
