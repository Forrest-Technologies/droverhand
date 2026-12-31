"""The instance's account email provider, selected once at startup."""

import ipaddress
import os

from drover.config import secret
from drover.mail.message import EmailMessage, EmailSender, EmailSendError, valid_address

__all__ = ["EmailMessage", "EmailSendError", "EmailSender", "load_sender", "valid_address"]

_PROVIDER = "Drover__Email__Provider"
_SMTP = "Drover__Email__Smtp__"
_RESEND = "Drover__Email__Resend__"
SETTINGS = (
    _PROVIDER,
    *(
        _SMTP + key
        for key in (
            "Host",
            "Port",
            "Security",
            "From",
            "Username",
            "Password",
            "PasswordFile",
            "TimeoutSeconds",
        )
    ),
    *(_RESEND + key for key in ("From", "ApiKey", "ApiKeyFile", "TimeoutSeconds")),
)


def _number(setting: str, default: int) -> int:
    try:
        number = int(os.getenv(setting) or default)
    except ValueError:
        number = 0
    if not 1 <= number <= 65535:
        raise ValueError(f"Set {setting} to a whole number from 1 through 65535.")
    return number


def _credential(setting: str) -> str:
    try:
        value = secret(setting)
    except (OSError, ValueError):
        value = ""
    if not value or not value.isascii() or not value.isprintable():
        raise ValueError(f"Supply one readable credential using {setting} or {setting}File.")
    return value


def _sender(prefix: str) -> str:
    address = os.getenv(prefix + "From", "")
    if not valid_address(address):
        raise ValueError(f"Set {prefix}From to a single email address.")
    return address


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_sender() -> EmailSender | None:
    provider = os.getenv(_PROVIDER, "").strip().lower()
    host = os.getenv(_SMTP + "Host", "").strip()
    if provider == "resend":
        from drover.mail.resend import ResendSender

        return ResendSender(
            _sender(_RESEND),
            _credential(_RESEND + "ApiKey"),
            _number(_RESEND + "TimeoutSeconds", 30),
        )
    if provider and provider != "smtp":
        raise ValueError(f"Set {_PROVIDER} to smtp or resend.")
    if not provider and not host:
        return None
    if not host:
        raise ValueError(f"Set {_SMTP}Host to the mail server's name.")
    security = (os.getenv(_SMTP + "Security") or "StartTls").lower()
    if security not in {"starttls", "sslonconnect", "none"}:
        raise ValueError(f"Set {_SMTP}Security to StartTls, SslOnConnect or None.")
    if security == "none":
        # Don't resolve a hostname for a plaintext connection, even localhost.
        if host.lower() == "localhost":
            host = "127.0.0.1"
        if not _loopback(host):
            raise ValueError(f"{_SMTP}Security=None requires a loopback host.")
    username = os.getenv(_SMTP + "Username", "")
    password = ""
    if username or os.getenv(_SMTP + "Password") or os.getenv(_SMTP + "PasswordFile"):
        password = _credential(_SMTP + "Password")
        if not username or not username.isascii() or not username.isprintable():
            raise ValueError(f"Set {_SMTP}Username when using a password.")
    from drover.mail.smtp import SmtpSender

    return SmtpSender(
        host,
        _number(_SMTP + "Port", 587),
        security,
        username,
        password,
        _sender(_SMTP),
        _number(_SMTP + "TimeoutSeconds", 30),
    )
