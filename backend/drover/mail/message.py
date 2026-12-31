"""The account service sends plain text to one mailbox. Adapters own all headers."""

import re
from dataclasses import dataclass
from typing import Literal, Protocol

type Failure = Literal["Unavailable", "Rejected", "InvalidRecipient"]
_ATOM = re.compile(r"[a-zA-Z0-9!#$%&'*+/=?^_`{|}~-]+")


class EmailSendError(Exception):
    def __init__(self, kind: Failure) -> None:
        self.kind = kind
        super().__init__(kind)


def valid_address(address: str) -> bool:
    """A bare mailbox. Never accept display names, groups or multiple recipients."""
    local, _, domain = address.partition("@")
    return (
        len(address) <= 254
        and len(local) <= 64
        and all(_ATOM.fullmatch(atom) for atom in local.split("."))
        and all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in domain.split(".")
        )
    )


@dataclass(frozen=True, slots=True, repr=False)
class EmailMessage:
    to: str
    subject: str
    text: str

    def __post_init__(self) -> None:
        if "\r" in self.subject or "\n" in self.subject:
            raise ValueError("An email subject must fit on one line.")
        if not valid_address(self.to):
            raise EmailSendError("InvalidRecipient")


class EmailSender(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def domain(self) -> str: ...

    async def send(self, message: EmailMessage) -> None: ...
