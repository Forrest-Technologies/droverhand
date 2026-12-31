"""Account mail runs after the HTTP response, including the account lookup."""

import hashlib
import logging
from collections.abc import Awaitable, Callable
from functools import partial

import asyncpg

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts, valid_account_email
from drover.mail import EmailMessage, EmailSender, EmailSendError, valid_address
from drover.policy import Policy
from drover.throttle import FixedWindows

_LOG = logging.getLogger(__name__)
_REGISTRATION = "Drover.Registration.v1"


class AccountMail:
    def __init__(
        self,
        accounts: Accounts,
        policy: Policy,
        sender: EmailSender | None,
        public_url: str | None,
    ) -> None:
        self._accounts = accounts
        self.sender = sender
        self.last_failure: str | None = None
        self._site = f"DroverHand at {public_url}" if public_url else "DroverHand"
        self._recipients = FixedWindows(policy.limit("MaxAccountEmailsPerRecipientPerHour"), 3600)
        self._server = FixedWindows(policy.limit("MaxAccountEmailsPerHour"), 3600)

    async def reset(self, email: str) -> None:
        await self._deliver(email, self._reset_message)

    async def registration(self, email: str, tickets: Tickets) -> None:
        if not valid_account_email(email):
            return
        await self._deliver(email, partial(self._registration_message, tickets))

    @staticmethod
    def verified(email: str, code: str | None, tickets: Tickets) -> bool:
        return tickets.unprotect(_REGISTRATION, (email,), code, ttl=30 * 60, max_length=1024) == b""

    async def _deliver(
        self, email: str, compose: Callable[[str], Awaitable[EmailMessage | None]]
    ) -> None:
        if self.sender is None or not valid_address(email):
            return
        # Charge the same allowance for unknown addresses, before any lookup or code rotation.
        key = hashlib.sha256(email.upper().encode()).digest()
        if not self._recipients.permit(key) or not self._server.permit("server"):
            _LOG.warning("Account email limit reached.")
            return
        try:
            message = await compose(email)
            if message is None:
                return
            await self.sender.send(message)
            self.last_failure = None
        except EmailSendError as error:
            self.last_failure = error.kind
            _LOG.warning("Account email delivery failed (%s).", error.kind)
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError):
            # The response has already been sent. Never log an exception containing message data.
            self.last_failure = "Unavailable"
            _LOG.warning("Account email delivery failed (Unavailable).")

    async def _reset_message(self, email: str) -> EmailMessage | None:
        issued = await self._accounts.reset_for_delivery(email)
        if issued is None:
            return None
        recipient, code = issued
        return EmailMessage(
            recipient,
            "Reset your DroverHand password",
            f"Use this code to reset your password for {self._site} within 15 minutes.\n\n"
            f"{code}\n\nIf you didn't request a reset, ignore this email.",
        )

    async def _registration_message(self, tickets: Tickets, email: str) -> EmailMessage:
        recipient = await self._accounts.registered_address(email)
        if recipient:
            return EmailMessage(
                recipient,
                "Your DroverHand account",
                f"You already have an account on {self._site}. "
                "Sign in or reset your password. If you didn't try to register, ignore this email.",
            )
        code = tickets.protect(_REGISTRATION, (email,), b"")
        return EmailMessage(
            email,
            "Verify your email for DroverHand",
            f"Use this code to create your account on {self._site} within 30 minutes.\n\n"
            f"{code}\n\nIf you didn't try to register, ignore this email.",
        )
