"""Cookie and bearer schemes share server-side session revocation."""

import hmac
import secrets
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr
from starlette.background import BackgroundTask

from drover.accounts.credentials import LIFETIME, Identity, Tickets
from drover.accounts.mail import AccountMail
from drover.accounts.service import REGISTRATION_REFUSAL, Accounts
from drover.http import Problem
from drover.policy import Policy
from drover.precedence import admitted

_SESSION = "__Host-Drover.Session"
_BROWSER = "__Host-Drover.Known"
_ANTIFORGERY = "__Host-Drover.Antiforgery"
_ANONYMOUS = UUID(int=0)
_ROLES = frozenset({"member", "owner", "admin"})


class SignIn(BaseModel):
    model_config = ConfigDict(strict=True)
    email: str
    password: SecretStr


class Registration(SignIn):
    displayName: str
    acceptedTermsVersion: str | None = None
    verificationCode: SecretStr | None = None


class Setup(SignIn):
    displayName: str
    setupCode: SecretStr | None = None


class PasswordChange(BaseModel):
    currentPassword: SecretStr
    newPassword: SecretStr


class EmailRequest(BaseModel):
    email: SecretStr


class Reset(BaseModel):
    email: str
    code: SecretStr
    newPassword: SecretStr


class Refresh(BaseModel):
    refreshToken: SecretStr


class Authentication:
    def __init__(self, accounts: Accounts, tickets: Tickets) -> None:
        self.accounts = accounts
        self.tickets = tickets

    async def identify(self, request: Request, *, cookie_only: bool = False) -> Identity | None:
        identity, _ = await self._identify(request, cookie_only=cookie_only)
        return identity

    async def require_member(self, request: Request, space: UUID) -> tuple[Identity, str]:
        identity, role = await self._identify(request, space=space, required=True)
        if not identity:
            raise Problem(401)
        if not space.int or role not in _ROLES or role is None:
            raise Problem(404)
        admitted.set(role)
        return identity, role

    async def _identify(
        self,
        request: Request,
        *,
        cookie_only: bool = False,
        space: UUID | None = None,
        required: bool = False,
    ) -> tuple[Identity | None, str | None]:
        authorization = request.headers.get("authorization", "")
        if not cookie_only and authorization.lower().startswith("bearer "):
            identity = self.tickets.read("access", authorization[7:])
            if not identity:
                raise Problem(401)
            valid, role = await self.accounts.check_session(
                identity, space=space, confirm_refresh=True
            )
            if not valid:
                raise Problem(401)
            return identity, role
        token = request.cookies.get(_SESSION, "")
        identity = self.tickets.read("session", token)
        renew = identity is not None and self.tickets.due_for_renewal(token)
        role = None
        if identity:
            valid, role = await self.accounts.check_session(identity, space=space, renew=renew)
            if not valid:
                identity = None
        # Where a person must be signed in, and a member of the space, the previous server said so
        # (UseAuthorization, then SpaceMembershipMiddleware) before its antiforgery filter ran.
        if required:
            if not identity:
                raise Problem(401)
            if space is not None and (not space.int or role not in _ROLES):
                raise Problem(404)
        if request.scope["type"] == "http" and request.method not in {"GET", "HEAD", "OPTIONS"}:
            proof = self.tickets.read("csrf", request.headers.get("x-xsrf-token"))
            browser = request.cookies.get(_ANTIFORGERY, "")
            if (
                not proof
                or not browser
                or not browser.isascii()
                or not hmac.compare_digest(proof.stamp, browser)
                or proof.user_id != (identity.user_id if identity else _ANONYMOUS)
                or proof.session_id != (identity.session_id if identity else _ANONYMOUS)
            ):
                raise Problem(400, "The antiforgery token is missing or invalid.")
        if identity and renew:
            renewal = Response()
            renewal.set_cookie(
                _SESSION,
                self.tickets.issue("session", identity),
                secure=True,
                httponly=True,
                samesite="lax",
            )
            proof = self.tickets.read("csrf", request.cookies.get("XSRF-TOKEN"))
            if (
                proof
                and proof.user_id == identity.user_id
                and proof.session_id == identity.session_id
                and proof.stamp == request.cookies.get(_ANTIFORGERY)
            ):
                renewal.set_cookie(
                    "XSRF-TOKEN", self.tickets.issue("csrf", proof), secure=True, samesite="strict"
                )
            request.state.session_renewal = renewal.headers.getlist("set-cookie")
        return identity, role

    async def require(self, request: Request) -> Identity:
        identity, _ = await self._identify(request, required=True)
        if not identity:
            raise Problem(401)
        return identity

    async def require_browser(self, request: Request) -> Identity:
        """The person signed in to this browser. A native credential does not stand in."""
        identity, _ = await self._identify(request, cookie_only=True, required=True)
        if not identity:
            raise Problem(401)
        return identity

    def antiforgery(self, response: Response, identity: Identity | None) -> None:
        browser = secrets.token_urlsafe(32)
        proof = Identity(
            identity.user_id if identity else _ANONYMOUS,
            identity.session_id if identity else _ANONYMOUS,
            browser,
        )
        response.set_cookie(_ANTIFORGERY, browser, secure=True, httponly=True, samesite="strict")
        response.set_cookie(
            "XSRF-TOKEN", self.tickets.issue("csrf", proof), secure=True, samesite="strict"
        )

    def cookies(self, response: Response, identity: Identity) -> None:
        response.set_cookie(
            _SESSION,
            self.tickets.issue("session", identity),
            secure=True,
            httponly=True,
            samesite="lax",
        )
        response.set_cookie(
            _BROWSER,
            self.tickets.issue("browser", identity),
            secure=True,
            httponly=True,
            samesite="strict",
            max_age=LIFETIME["browser"],
        )
        self.antiforgery(response, identity)

    def native(self, identity: Identity) -> dict[str, object]:
        return {
            "tokenType": "Bearer",
            "accessToken": self.tickets.issue("access", identity),
            "expiresIn": LIFETIME["access"],
            "refreshToken": self.tickets.issue("refresh", identity),
        }


async def _counted(request: Request) -> bool:
    """Spends one of the address's sign-in attempts, now that the person is known to be signed in.

    The previous server limited these operations after authorization: someone with no session is
    answered 401 and is never counted, so they cannot use up the allowance of an address they share.
    """
    attempt = getattr(request.state, "sign_in_attempt", None)
    return attempt is None or bool(await attempt())


def account_routes(
    auth: Authentication, setup_code: str | None, policy: Policy, mail: AccountMail
) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/antiforgery", status_code=204)
    async def antiforgery(request: Request, response: Response) -> None:
        auth.antiforgery(response, await auth.identify(request))

    @router.get("/status")
    async def status(request: Request) -> dict[str, object]:
        await auth.require(request)
        return policy.status()

    async def registration_terms() -> str | None:
        if not policy.enabled("OpenRegistration") or await auth.accounts.setup_open():
            raise Problem(404)
        return policy.terms if policy.enabled("RequireTermsAcceptance") else None

    def require_sender() -> None:
        if mail.sender is None:
            raise Problem(
                501, "Registration needs email verification, and this server cannot send email yet."
            )

    @router.get("/register")
    async def registration() -> dict[str, str | bool | None]:
        return {
            "termsVersion": await registration_terms(),
            "requiresEmailCode": policy.enabled("RequireEmailVerification"),
        }

    @router.post("/register/start", status_code=202)
    async def start_registration(request: Request, body: EmailRequest) -> Response:
        await auth.identify(request, cookie_only=True)
        await registration_terms()
        if not policy.enabled("RequireEmailVerification"):
            raise Problem(404)
        require_sender()
        return Response(
            status_code=202,
            background=BackgroundTask(
                mail.registration, body.email.get_secret_value(), auth.tickets
            ),
        )

    @router.post("/register", status_code=201)
    async def register(
        request: Request, response: Response, body: Registration
    ) -> dict[str, object]:
        await auth.identify(request, cookie_only=True)
        terms = await registration_terms()
        verify = policy.enabled("RequireEmailVerification")
        if verify:
            require_sender()
            code = body.verificationCode.get_secret_value() if body.verificationCode else None
            if not mail.verified(body.email, code, auth.tickets):
                raise Problem(400, REGISTRATION_REFUSAL)
        if terms is not None and terms != body.acceptedTermsVersion:
            raise Problem(400, f"You need to accept the current terms of service, version {terms}.")
        identity = await auth.accounts.register(
            body.email, body.displayName, body.password.get_secret_value(), terms, verified=verify
        )
        auth.cookies(response, identity)
        response.headers["location"] = "/api/session"
        return await auth.accounts.session(identity)

    @router.get("/setup")
    async def setup() -> dict[str, bool]:
        if not await auth.accounts.setup_open():
            raise Problem(404)
        return {"requiresCode": True}

    @router.post("/setup", status_code=201)
    async def create(request: Request, response: Response, body: Setup) -> dict[str, object]:
        await auth.identify(request, cookie_only=True)
        if not await auth.accounts.setup_open():
            raise Problem(404)
        candidate = body.setupCode.get_secret_value() if body.setupCode else ""
        if not setup_code or not hmac.compare_digest(
            candidate.replace("-", "").strip().upper().encode(), setup_code.encode()
        ):
            raise Problem(403, "The setup code is required.")
        identity = await auth.accounts.create_first(
            body.email, body.displayName, body.password.get_secret_value()
        )
        auth.cookies(response, identity)
        response.headers["location"] = "/api/session"
        return await auth.accounts.session(identity)

    @router.post("/sign-in")
    async def sign_in(request: Request, response: Response, body: SignIn) -> dict[str, object]:
        await auth.identify(request, cookie_only=True)
        identity = await auth.accounts.sign_in(
            body.email,
            body.password.get_secret_value(),
            auth.tickets.read("browser", request.cookies.get(_BROWSER)),
        )
        if not identity:
            raise Problem(401, "The email or password is not right.")
        auth.cookies(response, identity)
        return await auth.accounts.session(identity)

    @router.get("/session")
    async def session(request: Request) -> dict[str, object]:
        return await auth.accounts.session(await auth.require(request))

    @router.post("/sign-out", status_code=204)
    async def sign_out(request: Request, response: Response) -> None:
        await auth.accounts.end(await auth.require(request))
        response.delete_cookie(_SESSION, secure=True, httponly=True)

    @router.post("/native/session", response_model=None)
    async def native(request: Request) -> dict[str, object] | Response:
        identity = await auth.require_browser(request)
        if not await _counted(request):
            return Response(status_code=429)
        issued = await auth.accounts.start_native_session(identity)
        if issued is None:
            raise Problem(401)
        return auth.native(issued)

    @router.post("/native/refresh")
    async def refresh(body: Refresh) -> dict[str, object]:
        identity = auth.tickets.read("refresh", body.refreshToken.get_secret_value())
        issued = await auth.accounts.rotate_refresh(identity) if identity else None
        if issued is None:
            raise Problem(401)
        return auth.native(issued)

    @router.post("/account/password", status_code=204, response_model=None)
    async def change_password(
        request: Request, response: Response, body: PasswordChange
    ) -> Response | None:
        identity = await auth.require(request)
        if not await _counted(request):
            return Response(status_code=429)
        renewed = await auth.accounts.change_password(
            identity, body.currentPassword.get_secret_value(), body.newPassword.get_secret_value()
        )
        auth.cookies(response, renewed)
        return None

    @router.post("/password-reset/request", status_code=202)
    async def request_reset(request: Request, body: EmailRequest) -> Response:
        await auth.identify(request, cookie_only=True)
        if mail.sender is None:
            raise Problem(404)
        return Response(
            status_code=202, background=BackgroundTask(mail.reset, body.email.get_secret_value())
        )

    @router.post("/password-reset", status_code=204)
    async def reset_password(request: Request, body: Reset) -> None:
        await auth.identify(request)
        await auth.accounts.redeem_reset(
            body.email, body.code.get_secret_value(), body.newPassword.get_secret_value()
        )

    return router
