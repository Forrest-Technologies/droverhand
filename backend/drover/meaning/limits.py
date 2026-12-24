"""The limits of search by meaning. A space or a bot may lower one of the server's, never raise it."""

import json
from dataclasses import dataclass

from drover.policy import Policy


def lowest(limit: int, *settings: object) -> int:
    lower = [
        value
        for value in settings
        if isinstance(value, int) and not isinstance(value, bool) and value > 0
    ]
    return min([limit, *lower])


@dataclass(frozen=True, slots=True)
class SearchLimits:
    results: int
    characters: int

    @classmethod
    def resolve(cls, policy: Policy, space: str, bot: str) -> "SearchLimits":
        settings, own = json.loads(space), json.loads(bot)
        return cls(
            lowest(
                policy.limit("MaxMemorySearchResults"),
                settings.get("max_memory_search_results"),
                own.get("max_search_results"),
            ),
            lowest(
                policy.limit("MaxMemorySearchCharacters"),
                settings.get("max_memory_search_characters"),
                own.get("max_search_characters"),
            ),
        )


def indexed_messages(policy: Policy, space: str) -> int:
    return lowest(
        policy.limit("MaxIndexedMessagesPerSpace"), json.loads(space).get("max_indexed_messages")
    )
