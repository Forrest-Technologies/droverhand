"""Exercise account mail through the cookie API, real account storage and an offline sender."""

import asyncio
import secrets
import time
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.mail import EmailMessage, EmailSendError
from drover.policy import DEFAULT, Policy


class Mailbox:
    domain = "example.test"
    provider = "smtp"
    reject = False

    def __init__(self) -> None:
        self.messages: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        if self.reject:
            raise EmailSendError("Rejected")
        self.messages.append(message)


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> Mailbox:
    sender = Mailbox()
    monkeypatch.setenv("DROVER_PUBLIC_URL", "https://drover.example.test")
    monkeypatch.setattr("drover.app.load_sender", lambda: sender)
    return sender


def _client(pool: DatabasePool, policy: Policy = DEFAULT) -> httpx.AsyncClient:
    app = create_app(pool, Tickets([Fernet.generate_key()]), policy=policy)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://localhost")


async def _csrf(client: httpx.AsyncClient) -> dict[str, str]:
    await client.get("/api/antiforgery")
    return {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}


async def test_reset_request_is_indistinguishable_and_code_works_once(
    app_pool: DatabasePool,
    mailbox: Mailbox,
    caplog: pytest.LogCaptureFixture,
) -> None:
    accounts = Accounts(app_pool)
    email = f"Person-{uuid4()}@example.test"
    identity = await accounts.create_first(email, "Person", secrets.token_urlsafe(20))
    async with _client(app_pool) as client:
        path = "/api/password-reset/request"
        assert (await client.post(path, json={"email": email})).status_code == 400
        headers = await _csrf(client)
        for address in (email.lower(), "other@example.test", email + "\r\nCc: bad@example.test"):
            response = await client.post(path, headers=headers, json={"email": address})
            assert response.status_code == 202 and response.content == b""
        assert len(mailbox.messages) == 1
        message = mailbox.messages[0]
        assert message.to == email
        assert message.text.splitlines()[0] == (
            "Use this code to reset your password for DroverHand at "
            "https://drover.example.test within 15 minutes."
        )
        code = message.text.splitlines()[2]
        assert email not in caplog.text and code not in caplog.text
        body = {"email": email, "code": code, "newPassword": secrets.token_urlsafe(20)}
        for status in (204, 400):
            response = await client.post("/api/password-reset", headers=headers, json=body)
            assert response.status_code == status
        assert not await accounts.current(identity)
        assert await accounts.sign_in(email, body["newPassword"], None)


@pytest.mark.parametrize(
    ("overrides", "sent"),
    [
        ({}, 6),
        ({"MaxAccountEmailsPerRecipientPerHour": "20"}, 7),
        ({"MaxAccountEmailsPerHour": "2"}, 2),
    ],
)
async def test_account_mail_caps(
    app_pool: DatabasePool,
    mailbox: Mailbox,
    caplog: pytest.LogCaptureFixture,
    overrides: dict[str, str],
    sent: int,
) -> None:
    email = f"Sample-{uuid4()}@example.test"
    await Accounts(app_pool).create_first(email, "User", secrets.token_urlsafe(20))
    async with _client(app_pool, Policy.resolve(overrides=overrides)) as client:
        headers = await _csrf(client)
        for i in range(7):
            response = await client.post(
                "/api/password-reset/request",
                headers=headers,
                json={"email": email if i % 2 else email.lower()},
            )
            assert response.status_code == 202
        assert len(mailbox.messages) == sent
        if sent < 7:
            assert "Account email limit reached" in caplog.text
            assert email.lower() not in caplog.text.lower()
        code = mailbox.messages[-1].text.splitlines()[2]
        await Accounts(app_pool).redeem_reset(email, code, secrets.token_urlsafe(20))


async def test_unconfigured_mail(app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("drover.app.load_sender", lambda: None)
    async with _client(app_pool) as client:
        response = await client.post(
            "/api/password-reset/request",
            headers=await _csrf(client),
            json={"email": "sample@example.test"},
        )
        assert response.status_code == 404


async def test_status_tracks_delivery_without_disclosing_the_recipient(
    app_pool: DatabasePool,
    mailbox: Mailbox,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = f"{uuid4()}@example.test"
    password = secrets.token_urlsafe(20)
    await Accounts(app_pool).create_first(email, "Owner", password)
    for sender in (None, mailbox):
        monkeypatch.setattr("drover.app.load_sender", lambda sender=sender: sender)
        async with _client(app_pool) as client:
            signed_in = await client.post(
                "/api/sign-in",
                headers=await _csrf(client),
                json={"email": email, "password": password},
            )
            space = signed_in.json()["spaces"][0]["id"]
            for expected in ["off"] if not sender else ["ok", "warning", "ok"]:
                if sender:
                    sender.reject = expected == "warning"
                    result = await client.post(
                        "/api/password-reset/request",
                        headers={"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]},
                        json={"email": email},
                    )
                    assert result.status_code == 202
                report = await client.get(f"/api/spaces/{space}/status")
                assert email not in report.text and email not in caplog.text
                row = next(item for item in report.json()["rows"] if item["name"] == "Email")
                assert row["state"] == expected
                if expected == "ok":
                    assert row["summary"] == "Sending as example.test."
                elif expected == "warning":
                    assert "Rejected" in row["summary"] and "SMTP" in row["summary"]
                else:
                    assert "--reset-password" in row["summary"]


def _verification_policy() -> Policy:
    return Policy.resolve(
        overrides={
            "OpenRegistration": "true",
            "RequireEmailVerification": "true",
            "AllowPrivateAddresses": "false",
        }
    )


async def test_registration_requires_a_current_code_for_the_same_mailbox(
    app_pool: DatabasePool,
    database: asyncpg.Connection,
    mailbox: Mailbox,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    first = f"{uuid4()}@example.test"
    new = f"{uuid4()}@example.test"
    accounts = Accounts(app_pool)
    async with _client(app_pool, _verification_policy()) as client:
        path = "/api/register/start"
        headers = await _csrf(client)
        assert (await client.post(path, headers=headers, json={"email": new})).status_code == 404
        await accounts.create_first(first, "Owner", secrets.token_urlsafe(20))
        assert (await client.get("/api/register")).json() == {
            "termsVersion": None,
            "requiresEmailCode": True,
        }
        for email in (first, new, "isn't-supported@example.test"):
            response = await client.post(path, headers=headers, json={"email": email})
            assert response.status_code == 202 and not response.content
        existing, registration = mailbox.messages
        assert "already have an account" in existing.text and existing.to == first
        assert registration.to == new
        code = registration.text.splitlines()[2]
        assert code not in caplog.text and new not in caplog.text
        body = {"email": new, "displayName": "New user", "password": secrets.token_urlsafe(20)}
        rejected = []
        for change in (
            {},
            {"verificationCode": secrets.token_urlsafe(12)},
            {"email": first, "verificationCode": code},
        ):
            rejected.append(
                await client.post("/api/register", headers=headers, json={**body, **change})
            )
        body["verificationCode"] = code
        with monkeypatch.context() as clock:
            now = time.time()
            clock.setattr(time, "time", lambda: now + 1801)
            rejected.append(await client.post("/api/register", headers=headers, json=body))
        responses = await asyncio.gather(
            *(client.post("/api/register", headers=headers, json=body) for _ in range(2))
        )
        success, duplicate = sorted(responses, key=lambda response: response.status_code)
        assert success.status_code == 201
        rejected.append(duplicate)
        assert all(r.status_code == 400 and r.content == rejected[0].content for r in rejected)
        assert await database.fetchval("SELECT email_confirmed FROM users WHERE email=$1", new)


async def test_registration_verification_fails_closed_without_sender(
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("drover.app.load_sender", lambda: None)
    await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(20)
    )
    async with _client(app_pool, _verification_policy()) as client:
        headers = await _csrf(client)
        body = {
            "email": f"{uuid4()}@example.test",
            "password": secrets.token_urlsafe(20),
            "displayName": "New user",
        }
        for path in ("/api/register/start", "/api/register"):
            assert (await client.post(path, headers=headers, json=body)).status_code == 501
