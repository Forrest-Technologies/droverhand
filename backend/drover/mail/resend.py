"""Plain-text delivery through Resend's HTTPS API."""

from dataclasses import dataclass

import aiohttp

from drover.mail.message import EmailMessage, EmailSendError
from drover.providers.transport import guarded_connector


@dataclass(frozen=True, slots=True, repr=False)
class ResendSender:
    sender: str
    api_key: str
    timeout: int
    provider = "resend"

    @property
    def domain(self) -> str:
        return self.sender.partition("@")[2]

    async def send(self, message: EmailMessage) -> None:
        try:
            async with (
                aiohttp.ClientSession(
                    connector=guarded_connector(False),
                    timeout=aiohttp.ClientTimeout(total=self.timeout),
                ) as session,
                session.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    allow_redirects=False,
                    json={
                        "from": self.sender,
                        "to": [message.to],
                        "subject": message.subject,
                        "text": message.text,
                    },
                ) as response,
            ):
                # Provider errors can echo the original request. Only the status is needed.
                if 200 <= response.status < 300:
                    return
                if response.status < 500 and response.status not in (408, 429):
                    raise EmailSendError("Rejected")
        except (aiohttp.ClientError, OSError, ValueError):
            pass
        raise EmailSendError("Unavailable")
