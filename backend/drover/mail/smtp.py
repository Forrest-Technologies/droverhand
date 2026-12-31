"""SMTP submission to the operator's relay."""

import asyncio
import smtplib
import socket
import ssl
import threading
from contextlib import closing, suppress
from dataclasses import dataclass, field
from email.message import EmailMessage as MimeMessage
from email.utils import formatdate, make_msgid

from drover.mail.message import EmailMessage, EmailSendError, Failure


@dataclass
class _Submission:
    """One connection, shared only to interrupt a blocked worker when its caller leaves."""

    stopped: threading.Event = field(default_factory=threading.Event)
    client: smtplib.SMTP | None = None

    def cancel(self) -> None:
        self.stopped.set()
        sock = self.client.sock if self.client else None
        if sock is not None:
            # The worker owns close(). Shutdown wakes a read already waiting on the socket.
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)


@dataclass(frozen=True, slots=True, repr=False)
class SmtpSender:
    host: str
    port: int
    security: str
    username: str
    password: str
    sender: str
    timeout: int
    provider = "smtp"

    @property
    def domain(self) -> str:
        return self.sender.partition("@")[2]

    def _client(self) -> smtplib.SMTP:
        # Python 3.13.11 takes the TLS server name from the constructor for both modes.
        if self.security == "sslonconnect":
            return smtplib.SMTP_SSL(
                self.host, self.port, timeout=self.timeout, context=ssl.create_default_context()
            )
        return smtplib.SMTP(self.host, self.port, timeout=self.timeout)

    def _deliver(self, message: EmailMessage, submission: _Submission) -> Failure | None:
        # Translate replies here. SMTP errors can quote credentials, recipients or message text.
        try:
            mail = MimeMessage()
            mail["From"] = self.sender
            mail["To"] = message.to
            mail["Subject"] = message.subject
            mail["Date"] = formatdate(usegmt=True)
            mail["Message-ID"] = make_msgid(domain=self.domain)
            mail.set_content(message.text, charset="utf-8", cte="quoted-printable")
            if submission.stopped.is_set():
                return "Unavailable"
            with closing(self._client()) as client:
                submission.client = client
                if submission.stopped.is_set():
                    return "Unavailable"
                if self.security == "starttls":
                    client.starttls(context=ssl.create_default_context())
                if submission.stopped.is_set():
                    return "Unavailable"
                if self.username:
                    client.login(self.username, self.password)
                if submission.stopped.is_set():
                    return "Unavailable"
                client.send_message(mail, from_addr=self.sender, to_addrs=[message.to])
                # The relay has accepted DATA. Never wait for QUIT or report a late failure.
                if client.sock is not None:
                    with suppress(OSError):
                        client.sock.setblocking(False)
                        client.putcmd("QUIT")
        except smtplib.SMTPRecipientsRefused:
            return "InvalidRecipient"
        except smtplib.SMTPResponseException as exc:
            return "Unavailable" if 400 <= exc.smtp_code < 500 else "Rejected"
        except (OSError, ValueError, RuntimeError):
            return "Unavailable"
        return None

    async def send(self, message: EmailMessage) -> None:
        # smtplib blocks. A cancelled wait must also stop the worker sending after a slow login.
        submission = _Submission()
        try:
            async with asyncio.timeout(self.timeout):
                failure = await asyncio.to_thread(self._deliver, message, submission)
        except TimeoutError:
            submission.cancel()
            failure = "Unavailable"
        except asyncio.CancelledError:
            submission.cancel()
            raise
        if failure:
            raise EmailSendError(failure)
