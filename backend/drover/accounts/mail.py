"""Account mail runs after the HTTP response, including the account lookup."""

import hashlib
import logging

import asyncpg

from drover.accounts.service import Accounts
from drover.mail import EmailMessage, EmailSender, EmailSendError, valid_address
from drover.policy import Policy
from drover.throttle import FixedWindows

_LOG = logging.getLogger(__name__)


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
        if self.sender is None or not valid_address(email):
            return
        # Charge the same allowance for unknown addresses, before any lookup or code rotation.
        key = hashlib.sha256(email.upper().encode()).digest()
        if not self._recipients.permit(key) or not self._server.permit("server"):
            _LOG.warning("Account email limit reached.")
            return
        try:
            issued = await self._accounts.reset_for_delivery(email)
            if issued is None:
                return
            recipient, code = issued
            message = EmailMessage(
                recipient,
                "Reset your DroverHand password",
                f"Use this code to reset your password for {self._site} within 15 minutes.\n\n"
                f"{code}\n\nIf you didn't request a reset, ignore this email.",
            )
            await self.sender.send(message)
            self.last_failure = None
        except EmailSendError as error:
            self.last_failure = error.kind
            _LOG.warning("Account email delivery failed (%s).", error.kind)
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError):
            # The response has already been sent. Never log an exception containing message data.
            self.last_failure = "Unavailable"
            _LOG.warning("Account email delivery failed (Unavailable).")
