"""How much searching one server, space and person may do, from the deployment policy."""

import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock
from typing import Self
from uuid import UUID

from drover.accounts.preferences import units
from drover.http import Problem
from drover.limits import _lower
from drover.policy import UNLIMITED, Policy


@dataclass(frozen=True, slots=True)
class SearchLimits:
    """The deployment's limits, each narrowed by the space's own setting where it has one."""

    candidates: int
    seconds: int
    characters: int
    per_user: int
    per_space: int
    everywhere: int

    @classmethod
    def resolve(cls, policy: Policy, space: str = "{}") -> Self:
        settings = json.loads(space)
        return cls(
            _lower(policy.values["MaxSearchCandidates"], settings.get("max_search_candidates")),
            _lower(policy.values["MaxSearchSeconds"], settings.get("max_search_seconds")),
            _lower(policy.values["MaxSearchQueryLength"], settings.get("max_search_query_length")),
            _lower(
                policy.values["MaxConcurrentSearchesPerUser"],
                settings.get("max_concurrent_searches_per_user"),
            ),
            _lower(
                policy.values["MaxConcurrentSearchesPerSpace"],
                settings.get("max_concurrent_searches_per_space"),
            ),
            _lower(policy.values["MaxConcurrentSearches"]),
        )

    def accept(self, query: str | None) -> str:
        """The words to look for, or the refusal a person reads. The refusal never repeats them."""
        words = (query or "").strip()
        if not words:
            raise Problem(400, "Say what to look for.")
        if units(words) > self.characters:
            raise Problem(400, f"Search for at most {self.characters:,} characters.")
        return words

    @property
    def milliseconds(self) -> int:
        """PostgreSQL's statement_timeout, where 0 is no timeout."""
        return 0 if self.seconds == UNLIMITED else min(self.seconds * 1000, UNLIMITED)


class SearchLimiter:
    """Counts the searches running in this process."""

    def __init__(self) -> None:
        self.users: Counter[UUID] = Counter()
        self.spaces: Counter[UUID] = Counter()
        self.lock = Lock()

    @contextmanager
    def lease(self, space: UUID, user: UUID, limits: SearchLimits) -> Iterator[None]:
        with self.lock:
            if (
                self.users.total() >= limits.everywhere
                or self.spaces[space] >= limits.per_space
                or self.users[user] >= limits.per_user
            ):
                raise Problem(
                    429,
                    "Too many conversation searches are running right now. Try again in a moment.",
                )
            self.spaces[space] += 1
            self.users[user] += 1
        try:
            yield
        finally:
            with self.lock:
                for counts, key in ((self.users, user), (self.spaces, space)):
                    counts[key] -= 1
                    if not counts[key]:
                        del counts[key]
