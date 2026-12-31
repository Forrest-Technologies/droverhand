"""Exercise account mail over a loopback SMTP relay and a local HTTPS Resend stand-in."""

import asyncio
import json
import secrets
import ssl
from contextlib import suppress
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest
from conformance_http import FIXTURES, load
from standin_tls import certificate, recorded_at

from drover.config import accept_reference_names
from drover.mail import SETTINGS, EmailMessage, EmailSendError, load_sender, resend
from drover.mail.smtp import SmtpSender

_SMTP = "Drover__Email__Smtp__"
_RESEND = "Drover__Email__Resend__"
_PROVIDER = "Drover__Email__Provider"
_FROM = "accounts@example.test"
_TO = "o'neill+test@example.test"
_MESSAGE = EmailMessage(_TO, "A café", "Your code is café.\n.Second line.")


@pytest.fixture(autouse=True)
def no_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in SETTINGS:
        monkeypatch.setenv(key, "")


@pytest.mark.parametrize(
    "address",
    [
        "two@example.test,other@example.test",
        "one@example.test\r\nCc: other@example.test",
        "one@-test",
        "a..b@example.test",
        "a@",
        "bad",
        "@test",
        "Name <one@example.test>",
    ],
)
def test_single_mailbox_only(address: str) -> None:
    with pytest.raises(EmailSendError, match="InvalidRecipient") as exc:
        EmailMessage(address, "Hello", "Message")
    assert address not in repr(exc.value)


def test_headers_and_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _TO not in repr(_MESSAGE) and _MESSAGE.text not in str(_MESSAGE)
    with pytest.raises(ValueError, match="subject"):
        EmailMessage(_TO, "Hello\nBcc: someone@example.test", "")
    monkeypatch.setenv(_SMTP + "Host", "localhost")
    monkeypatch.setenv(_SMTP + "From", _FROM + "\r\n")
    with pytest.raises(ValueError, match="Smtp__From"):
        load_sender()


def test_startup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert load_sender() is None
    env = {(_SMTP + "Host").upper(): "relay.example.test"}
    accept_reference_names(env)
    monkeypatch.setenv(_SMTP + "Host", env[_SMTP + "Host"])
    monkeypatch.setenv(_SMTP + "From", _FROM)
    smtp = load_sender()
    assert isinstance(smtp, SmtpSender)
    assert (smtp.port, smtp.timeout, smtp.security) == (587, 30, "starttls")
    monkeypatch.setenv(_SMTP + "Security", "None")
    with pytest.raises(ValueError, match="Security"):
        load_sender()
    monkeypatch.setenv(_SMTP + "Security", "SslOnConnect")
    monkeypatch.setenv(_SMTP + "Username", "service")
    key = secrets.token_hex()
    path = tmp_path / "credential"
    path.write_text(key + "\n")
    path.chmod(0o600)
    for provider, prefix, name in (("smtp", _SMTP, "Password"), ("resend", _RESEND, "ApiKey")):
        monkeypatch.setenv(_PROVIDER, provider)
        monkeypatch.setenv(prefix + "From", _FROM)
        monkeypatch.setenv(prefix + name + "File", str(path))
        sender = load_sender()
        assert sender and sender.provider == provider and sender.domain == "example.test"
        assert key not in repr(sender)
        monkeypatch.setenv(prefix + name, key)
        with pytest.raises(ValueError, match=name + "File") as exc:
            load_sender()
        assert key not in str(exc.value)


async def test_resend(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    key = secrets.token_hex()
    monkeypatch.setenv(_PROVIDER, "resend")
    monkeypatch.setenv(_RESEND + "From", _FROM)
    monkeypatch.setenv(_RESEND + "ApiKey", key)
    sender = load_sender()
    assert sender
    exchanges = load("mail", "resend", {"{secret}": key, "{recipient}": _TO})
    async with recorded_at(("api.resend.com",), exchanges, resend) as server:
        await sender.send(_MESSAGE)
        (request,) = server.sent
        assert request.headers["Authorization"] == f"Bearer {key}"
        assert json.loads(request.body) == {
            "to": [_TO],
            "from": _FROM,
            "subject": _MESSAGE.subject,
            "text": _MESSAGE.text,
        }
        for kind in ("Rejected", "Unavailable", "Unavailable", "Rejected"):
            with pytest.raises(EmailSendError) as exc:
                await sender.send(_MESSAGE)
            assert str(exc.value) == kind and exc.value.__context__ is None
        assert len(server.sent) == len(exchanges)
    for private in (key, _TO, _MESSAGE.text):
        assert private not in caplog.text


@dataclass
class Relay:
    failure: str = ""
    upgrade: ssl.SSLContext | None = None
    commands: list[bytes] = field(default_factory=list)
    received: bytes = b""
    paused: asyncio.Event = field(default_factory=asyncio.Event)
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    password: str = field(default_factory=secrets.token_hex)

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        replies = json.loads((FIXTURES / "mail/smtp.json").read_text())["responses"]

        def reply(text: str) -> None:
            writer.write((text + "\r\n").encode())

        try:
            if self.failure == "slow":
                await reader.read()
                return
            reply(replies["greeting"])
            while line := await reader.readline():
                self.commands.append(line)
                verb = line.split()[0].decode().upper()
                if self.failure == f"cancel-{verb}" or verb == "QUIT":
                    # Withhold the reply until the client closes. QUIT must never delay success.
                    self.paused.set()
                    await reader.read()
                    return
                if self.upgrade is not None:
                    if verb == "EHLO":
                        reply("250-localhost\r\n250 STARTTLS")
                        continue
                    if verb == "STARTTLS":
                        reply("220 Ready")
                        await writer.start_tls(self.upgrade)
                        self.upgrade = None
                        continue
                if self.failure == verb:
                    reply(f"550 {_TO} {self.password} refused")
                    continue
                reply(replies[verb])
                if verb == "DATA":
                    self.received = (await reader.readuntil(b"\r\n.\r\n"))[:-3]
                    reply(replies["accepted"])
        except ConnectionError:
            pass
        finally:
            writer.close()
            # smtplib may close the TCP connection immediately after sending QUIT.
            with suppress(ConnectionResetError):
                await writer.wait_closed()
            self.closed.set()


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        ("", None),
        ("AUTH", "Rejected"),
        ("RCPT", "InvalidRecipient"),
        ("tls", "Unavailable"),
        ("slow", "Unavailable"),
        ("cancel-EHLO", None),
        ("cancel-AUTH", None),
        ("cancel-RCPT", None),
    ],
)
async def test_smtp(
    failure: str,
    kind: str | None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    relay = Relay(failure)
    async with await asyncio.start_server(relay.serve, "127.0.0.1", 0) as server:
        monkeypatch.setenv(_SMTP + "Host", "127.0.0.1")
        monkeypatch.setenv(_SMTP + "Port", str(server.sockets[0].getsockname()[1]))
        monkeypatch.setenv(_SMTP + "Security", "StartTls" if failure == "tls" else "None")
        monkeypatch.setenv(_SMTP + "Username", "service")
        monkeypatch.setenv(_SMTP + "Password", relay.password)
        monkeypatch.setenv(_SMTP + "From", _FROM)
        monkeypatch.setenv(_SMTP + "TimeoutSeconds", "1" if failure == "slow" else "10")
        sender = load_sender()
        assert sender
        try:
            if failure.startswith("cancel-"):
                task = asyncio.create_task(sender.send(_MESSAGE))
                await asyncio.wait_for(relay.paused.wait(), 5)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif kind:
                with pytest.raises(EmailSendError) as exc:
                    await sender.send(_MESSAGE)
                assert str(exc.value) == kind and exc.value.__context__ is None
            else:
                await sender.send(_MESSAGE)
        finally:
            await asyncio.wait_for(relay.closed.wait(), 5)
        if failure:
            assert not relay.received
            if failure in ("tls", "cancel-EHLO"):
                assert not any(line.upper().startswith(b"AUTH") for line in relay.commands)
        else:
            body = relay.received.replace(b"\r\n..", b"\r\n.")
            mail = BytesParser(policy=policy.default).parsebytes(body)
            assert (mail["To"], mail["From"], mail["Subject"]) == (_TO, _FROM, _MESSAGE.subject)
            assert mail.get_content().replace("\r\n", "\n").rstrip() == _MESSAGE.text
        for private in (relay.password, _TO, _MESSAGE.text):
            assert private not in caplog.text
    with pytest.raises(EmailSendError, match="Unavailable"):
        await sender.send(_MESSAGE)


@pytest.mark.parametrize("implicit", [False, True])
async def test_smtp_tls(implicit: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    server_context, client_context = certificate(("localhost",))
    relay = Relay(upgrade=None if implicit else server_context)
    async with await asyncio.start_server(
        relay.serve, "127.0.0.1", 0, ssl=server_context if implicit else None
    ) as server:
        monkeypatch.setattr(ssl, "create_default_context", lambda: client_context)
        monkeypatch.setenv(_SMTP + "Host", "localhost")
        monkeypatch.setenv(_SMTP + "Port", str(server.sockets[0].getsockname()[1]))
        monkeypatch.setenv(_SMTP + "From", _FROM)
        if implicit:
            monkeypatch.setenv(_SMTP + "Security", "SslOnConnect")
        sender = load_sender()
        assert sender
        await sender.send(_MESSAGE)
        await asyncio.wait_for(relay.closed.wait(), 5)
        assert relay.received and relay.upgrade is None
