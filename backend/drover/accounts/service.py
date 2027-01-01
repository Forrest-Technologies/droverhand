"""Session checks and sign-in under user-only database scopes."""

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from uuid import UUID, uuid4

import asyncpg

from drover.accounts.credentials import Identity, PasswordChecks, hash_password
from drover.catalog import seed_tools
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem

SESSIONS_ENDED_CHANNEL = "drover_sessions_ended"
"""Carries a user id after sessions of that person end, so open streams check at once."""

_LOG = logging.getLogger(__name__)
REGISTRATION_REFUSAL = "That email cannot be used to register."
_RESET_ATTEMPTS = 5
_RESET_ITERATIONS = 100_000
_RESET_DECOY_SALT = bytes(16)

# A session ($1) that is still good, with its person ($2) and their role in a space ($3) or none.
_SESSION = """SELECT u.security_stamp, m.role, s.refresh_generation, s.refresh_confirmed
              FROM users u JOIN user_sessions s ON s.user_id=u.id
              LEFT JOIN memberships m ON m.user_id=u.id AND m.space_id=$3
              WHERE s.id=$1 AND u.id=$2
                AND s.last_seen_at > now() - interval '14 days'
                AND s.created_at > now() - interval '14 days'"""
# The same, and the session's renewal in the same statement. The stamp is compared after it, so
# only a commit keeps the renewal. `renewed` is null when the session ended meanwhile.
_RENEWED_SESSION = f"""WITH good AS ({_SESSION}),
              renewed AS (UPDATE user_sessions SET last_seen_at=now()
                          WHERE id=$1 AND EXISTS(SELECT 1 FROM good) RETURNING true AS done)
              SELECT good.*, (SELECT done FROM renewed) AS renewed FROM good"""  # noqa: S608


async def _announce_ended(work: TenantWork, user: UUID) -> None:
    # Delivered only if the transaction commits. A listener still asks the database.
    await work.connection.execute("SELECT pg_notify($1, $2)", SESSIONS_ENDED_CHANNEL, user.hex)


def valid_account_email(email: str) -> bool:
    return (
        len(email) <= 256
        and email.count("@") == 1
        and not email.startswith("@")
        and not email.endswith("@")
        and all(
            c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._@+"
            for c in email
        )
    )


class Accounts:
    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool
        self._checks = PasswordChecks()

    def _begin(self, user: UUID | None = None, space: UUID | None = None) -> TenantWork:
        return TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin()

    async def setup_open(self) -> bool:
        async with self._begin() as work:
            return bool(await work.connection.fetchval("SELECT user_count = 0 FROM sys.health()"))

    async def create_first(self, email: str, display_name: str, password: str) -> Identity:
        return await self._create(email, display_name, password, first=True, terms=None)

    async def register(
        self,
        email: str,
        display_name: str,
        password: str,
        terms: str | None,
        *,
        verified: bool = False,
    ) -> Identity:
        return await self._create(
            email, display_name, password, first=False, terms=terms, verified=verified
        )

    async def _create(
        self,
        email: str,
        display_name: str,
        password: str,
        *,
        first: bool,
        terms: str | None,
        verified: bool = False,
    ) -> Identity:
        if not display_name.strip() or len(display_name.encode("utf-16-le")) > 400:
            raise Problem(400, "A display name of up to 200 characters is required.")
        if not valid_account_email(email):
            raise Problem(400, "Invalid email address." if first else REGISTRATION_REFUSAL)
        if len(password.encode("utf-16-le")) < 24:
            raise Problem(400, "Passwords must be at least 12 characters.")
        identity = Identity(uuid4(), uuid4(), secrets.token_hex(20).upper())
        hashed = await asyncio.to_thread(hash_password, password)
        space = uuid4()
        async with self._begin(identity.user_id, space) as work:
            db = work.connection
            await db.execute("SELECT pg_advisory_xact_lock($1)", 0x44524F5645520002)
            if bool(await db.fetchval("SELECT user_count FROM sys.health()")) == first:
                raise Problem(404)
            created = await db.fetchval(
                """INSERT INTO users(id,email,normalized_email,user_name,normalized_user_name,
                    password_hash,security_stamp,concurrency_stamp,email_confirmed,phone_number_confirmed,
                    two_factor_enabled,lockout_enabled,access_failed_count)
                VALUES ($1,$2::text,$3,$2,$3,$4,$5,$6,$7,false,false,true,0)
                ON CONFLICT (normalized_user_name) DO NOTHING RETURNING id""",
                identity.user_id,
                email,
                email.upper(),
                hashed,
                identity.stamp,
                str(uuid4()),
                verified,
            )
            if created is None:
                raise Problem(400, REGISTRATION_REFUSAL)
            if terms is not None:
                await db.execute(
                    "UPDATE users SET terms_version=$2,terms_accepted_at=now() WHERE id=$1",
                    identity.user_id,
                    terms,
                )
            await db.execute(
                "INSERT INTO user_profiles(user_id,display_name) VALUES($1,$2)",
                identity.user_id,
                display_name.strip(),
            )
            if first:
                await db.execute("INSERT INTO server_owner(user_id) VALUES($1)", identity.user_id)
            await db.execute(
                "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'personal',$2,$3)",
                space,
                display_name.strip(),
                f"personal-{space.hex}",
            )
            await db.execute(
                """INSERT INTO memberships(id,space_id,user_id,role)
                              VALUES($1,$2,$3,'owner')""",
                uuid4(),
                space,
                identity.user_id,
            )
            await seed_tools(work, space)
            # AccountService: a new space gets every built-in this server registers. Imported
            # here: the tool module reaches drover.agents, which imports this module.
            from drover.websearch import tool as web_search

            await web_search.ensure_search_tool(work, space, web_search.configured())
            await self._open(work, identity)
            await work.commit()
        return identity

    async def sign_in(self, email: str, password: str, browser: Identity | None) -> Identity | None:
        async with self._begin() as work:
            user: UUID = (
                await work.connection.fetchval(
                    "SELECT user_id FROM sys.find_user_for_sign_in($1)", email
                )
                or uuid4()
            )
        async with self._begin(user) as work:
            account = await work.connection.fetchrow(
                "SELECT password_hash, security_stamp FROM users WHERE id = $1", user
            )
            stamp = account["security_stamp"] if account else None
            known = bool(browser and browser.user_id == user and stamp and browser.stamp == stamp)
            attempt = await work.connection.fetchval(
                """
                UPDATE users SET
                    known_browser_access_failed_count = known_browser_access_failed_count +
                        CASE WHEN lockout_enabled AND $2 THEN 1 ELSE 0 END,
                    access_failed_count = access_failed_count +
                        CASE WHEN lockout_enabled AND NOT $2 THEN 1 ELSE 0 END
                WHERE id = $1 AND (NOT lockout_enabled OR
                    coalesce(CASE WHEN $2 THEN known_browser_lockout_end ELSE lockout_end END,
                             '-infinity') <= now())
                RETURNING CASE WHEN NOT lockout_enabled THEN 0
                    WHEN $2 THEN known_browser_access_failed_count ELSE access_failed_count END
                """,
                user,
                known,
            )
            await work.commit()
        encoded = (
            account["password_hash"] if account and attempt is not None and attempt <= 5 else None
        )
        valid = await self._checks.verify(password, encoded)
        async with self._begin(user) as work:
            if not valid or not stamp:
                await work.connection.execute(
                    """
                    UPDATE users SET
                        known_browser_access_failed_count = CASE WHEN $2 THEN 0
                            ELSE known_browser_access_failed_count END,
                        access_failed_count = CASE WHEN $2 THEN access_failed_count ELSE 0 END,
                        known_browser_lockout_end = CASE WHEN $2 THEN now() + interval '5 minutes'
                            ELSE known_browser_lockout_end END,
                        lockout_end = CASE WHEN $2 THEN lockout_end ELSE now() + interval '5 minutes' END
                    WHERE id = $1 AND lockout_enabled AND $3::integer >= 5
                    """,
                    user,
                    known,
                    attempt or 0,
                )
                await work.commit()
                return None
            accepted = await work.connection.fetchval(
                """
                UPDATE users SET
                    known_browser_access_failed_count = CASE WHEN $2 THEN 0
                        ELSE known_browser_access_failed_count END,
                    access_failed_count = CASE WHEN $2 THEN access_failed_count ELSE 0 END
                WHERE id = $1 AND security_stamp = $3 AND password_hash = $4
                    AND (NOT lockout_enabled OR
                         coalesce(CASE WHEN $2 THEN known_browser_lockout_end ELSE lockout_end END,
                                  '-infinity') <= now())
                RETURNING true
                """,
                user,
                known,
                stamp,
                encoded,
            )
            if not accepted:
                return None
            identity = Identity(user, uuid4(), stamp)
            await self._open(work, identity)
            await work.commit()
            return identity

    @staticmethod
    async def _open(work: TenantWork, identity: Identity) -> None:
        await work.connection.execute(
            """DELETE FROM user_sessions
               WHERE last_seen_at < now() - interval '14 days'
                  OR created_at < now() - interval '14 days'"""
        )
        await work.connection.execute(
            """INSERT INTO user_sessions(id, user_id, created_at, last_seen_at)
               VALUES ($1, $2, now(), now())""",
            identity.session_id,
            identity.user_id,
        )

    async def current(self, identity: Identity, *, renew: bool = False) -> bool:
        valid, _ = await self.check_session(identity, renew=renew)
        return valid

    @staticmethod
    async def lock_current(work: TenantWork, identity: Identity) -> bool:
        """Keep logout and security stamp changes ordered with this transaction's commit."""
        stamp = await work.connection.fetchval(
            """WITH held AS (
                 SELECT u.security_stamp, s.last_seen_at, s.created_at
                 FROM users u JOIN user_sessions s ON s.user_id=u.id
                 WHERE s.id=$1 AND u.id=$2 FOR SHARE OF u,s
               )
               SELECT security_stamp FROM held
               WHERE last_seen_at > clock_timestamp() - interval '14 days'
                 AND created_at > clock_timestamp() - interval '14 days'""",
            identity.session_id,
            identity.user_id,
        )
        return bool(stamp and hmac.compare_digest(identity.stamp.encode(), stamp.encode()))

    async def check_session(
        self,
        identity: Identity,
        *,
        space: UUID | None = None,
        renew: bool = False,
        confirm_refresh: bool = False,
    ) -> tuple[bool, str | None]:
        # Only the caller's user scope is active. The requested space is still untrusted.
        async with self._begin(identity.user_id) as work:
            row = await work.connection.fetchrow(
                _RENEWED_SESSION if renew else _SESSION,
                identity.session_id,
                identity.user_id,
                space,
            )
            if (
                not row
                or not row["security_stamp"]
                or not hmac.compare_digest(identity.stamp.encode(), row["security_stamp"].encode())
            ):
                return False, None
            changed = False
            if (
                confirm_refresh
                and not row["refresh_confirmed"]
                and row["refresh_generation"] == identity.refresh_generation
            ):
                changed = bool(
                    await work.connection.fetchval(
                        """UPDATE user_sessions SET refresh_confirmed=true
                           WHERE id=$1 AND refresh_generation=$2 AND NOT refresh_confirmed
                           RETURNING true""",
                        identity.session_id,
                        identity.refresh_generation,
                    )
                )
            if renew:
                if not row["renewed"]:
                    return False, None
                changed = True
            if changed:
                await work.commit()
            return True, row["role"]

    async def start_native_session(self, identity: Identity) -> Identity | None:
        async with self._begin(identity.user_id) as work:
            row = await self._locked_session(work, identity)
            if row is None:
                return None
            generation = int(row["refresh_generation"]) + 1
            await work.connection.execute(
                """UPDATE user_sessions
                   SET refresh_generation=$2,refresh_confirmed=false,last_seen_at=now()
                   WHERE id=$1""",
                identity.session_id,
                generation,
            )
            await work.commit()
            return Identity(identity.user_id, identity.session_id, identity.stamp, generation)

    async def rotate_refresh(self, identity: Identity) -> Identity | None:
        async with self._begin(identity.user_id) as work:
            row = await self._locked_session(work, identity)
            if row is None:
                return None
            current = int(row["refresh_generation"])
            confirmed = bool(row["refresh_confirmed"])
            if identity.refresh_generation == current:
                generation = current + 1
                await work.connection.execute(
                    """UPDATE user_sessions
                       SET refresh_generation=$2,refresh_confirmed=false,last_seen_at=now()
                       WHERE id=$1""",
                    identity.session_id,
                    generation,
                )
                await work.commit()
                return Identity(identity.user_id, identity.session_id, identity.stamp, generation)
            if identity.refresh_generation == current - 1 and not confirmed:
                await work.connection.execute(
                    "UPDATE user_sessions SET last_seen_at=now() WHERE id=$1",
                    identity.session_id,
                )
                await work.commit()
                return Identity(identity.user_id, identity.session_id, identity.stamp, current)
            await work.connection.execute(
                "DELETE FROM user_sessions WHERE id=$1", identity.session_id
            )
            await _announce_ended(work, identity.user_id)
            await work.commit()
            _LOG.warning(
                "Reused refresh token revoked session %s for user %s",
                identity.session_id,
                identity.user_id,
            )
            return None

    @staticmethod
    async def _locked_session(work: TenantWork, identity: Identity) -> asyncpg.Record | None:
        row = await work.connection.fetchrow(
            """SELECT s.refresh_generation,s.refresh_confirmed,u.security_stamp
               FROM user_sessions s JOIN users u ON u.id=s.user_id
               WHERE s.id=$1 AND s.user_id=$2
                 AND s.last_seen_at > now() - interval '14 days'
                 AND s.created_at > now() - interval '14 days'
               FOR UPDATE OF s""",
            identity.session_id,
            identity.user_id,
        )
        if (
            row is None
            or not row["security_stamp"]
            or not hmac.compare_digest(identity.stamp.encode(), row["security_stamp"].encode())
        ):
            return None
        return row

    async def end(self, identity: Identity) -> None:
        async with self._begin(identity.user_id) as work:
            await work.connection.execute(
                "DELETE FROM user_sessions WHERE id=$1", identity.session_id
            )
            await _announce_ended(work, identity.user_id)
            await work.commit()

    async def session(self, identity: Identity) -> dict[str, object]:
        async with self._begin(identity.user_id) as work:
            user = await work.connection.fetchrow(
                """SELECT u.email, p.display_name FROM users u
                   JOIN user_profiles p ON p.user_id=u.id WHERE u.id=$1""",
                identity.user_id,
            )
            if user is None:
                raise PermissionError("Session is no longer valid")
            spaces = await work.connection.fetch(
                "SELECT space_id AS id, kind, name, slug, role FROM sys.memberships_for_user()"
            )
            return {
                "userId": str(identity.user_id),
                "displayName": user["display_name"],
                "email": user["email"],
                "spaces": [dict(row) for row in spaces],
            }

    async def change_password(self, identity: Identity, current: str, replacement: str) -> Identity:
        user = identity.user_id
        async with self._begin(user) as work:
            attempt = await work.connection.fetchval(
                """UPDATE user_sessions SET failed_password_changes = failed_password_changes + 1
                   WHERE id=$1 RETURNING failed_password_changes""",
                identity.session_id,
            )
            if not attempt:
                raise Problem(401)
            stored = await work.connection.fetchval(
                "SELECT password_hash FROM users WHERE id=$1 AND security_stamp=$2",
                user,
                identity.stamp,
            )
            await work.commit()
        if not await self._checks.verify(current, stored if attempt <= 5 else None):
            if attempt >= 5:
                await self.end(identity)
                raise Problem(
                    401,
                    "The current password was wrong too many times, so this session was signed out.",
                )
            raise Problem(400, "The current password is not right.")
        valid = len(replacement.encode("utf-16-le")) >= 24
        hashed = await asyncio.to_thread(hash_password, replacement) if valid else None
        stamp = secrets.token_hex(20).upper()
        async with self._begin(user) as work:
            if not await work.connection.fetchval(
                """UPDATE user_sessions SET failed_password_changes=0
                   WHERE id=$1 RETURNING true""",
                identity.session_id,
            ):
                raise Problem(401)
            if not valid:
                await work.commit()
                raise Problem(400, "Passwords must be at least 12 characters.")
            if not await work.connection.fetchval(
                """UPDATE users SET password_hash=$1, security_stamp=$2, concurrency_stamp=$3
                   WHERE id=$4 AND password_hash=$5 AND security_stamp=$6 RETURNING true""",
                hashed,
                stamp,
                str(uuid4()),
                user,
                stored,
                identity.stamp,
            ):
                raise Problem(400, "The current password is not right.")
            await work.connection.execute(
                "DELETE FROM user_sessions WHERE id<>$1", identity.session_id
            )
            await _announce_ended(work, user)
            await work.commit()
        return Identity(user, identity.session_id, stamp)

    async def _find_user(self, email: str) -> UUID | None:
        async with self._begin() as work:
            user: UUID | None = await work.connection.fetchval(
                "SELECT user_id FROM sys.find_user_for_sign_in($1)", email
            )
            await work.commit()
            return user

    async def registered_address(self, email: str) -> str | None:
        user = await self._find_user(email)
        if not user:
            return None
        async with self._begin(user) as work:
            address: str | None = await work.connection.fetchval(
                "SELECT email FROM users WHERE id=$1", user
            )
            return address

    async def issue_reset(self, email: str) -> str | None:
        issued = await self.reset_for_delivery(email)
        return issued[1] if issued else None

    async def reset_for_delivery(self, email: str) -> tuple[str, str] | None:
        """Use the stored mailbox even when the caller supplied a different spelling."""
        user = await self._find_user(email)
        if not user:
            return None
        code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12))
        salt = secrets.token_bytes(16)
        digest = await asyncio.to_thread(_reset_digest, code, salt)
        async with self._begin(user) as work:
            address = await work.connection.fetchval(
                """INSERT INTO user_tokens(user_id,login_provider,name,value)
                   VALUES($1,'Drover','PasswordReset',
                   floor(extract(epoch FROM now()))::bigint + 900 || ':0:' || $2::text || ':' || $3::text)
                   ON CONFLICT (user_id,login_provider,name) DO UPDATE SET value=excluded.value
                   RETURNING (SELECT email FROM users WHERE id=$1)""",
                user,
                salt.hex().upper(),
                digest,
            )
            await work.commit()
        return address, f"{code[:4]}-{code[4:8]}-{code[8:]}"

    async def redeem_reset(self, email: str, code: str, replacement: str) -> None:
        user = await self._find_user(email) or uuid4()
        if len(replacement.encode("utf-16-le")) < 24:
            raise Problem(400, "Passwords must be at least 12 characters.")
        hashed = await asyncio.to_thread(hash_password, replacement)
        normalized = code.replace("-", "").strip().upper()
        async with self._begin(user) as work:
            stored = await work.connection.fetchval(
                """SELECT value FROM user_tokens WHERE user_id=$1 AND login_provider='Drover'
                   AND name='PasswordReset' FOR UPDATE""",
                user,
            )
            expires, attempts, salt, digest = _reset_record(stored)
            guess = await asyncio.to_thread(_reset_digest, normalized, salt)
            valid = (
                attempts < _RESET_ATTEMPTS
                and expires > time.time()
                and hmac.compare_digest(guess.encode(), digest.encode())
            )
            if not valid:
                if stored and attempts < _RESET_ATTEMPTS:
                    if attempts + 1 >= _RESET_ATTEMPTS:
                        await work.connection.execute(
                            """DELETE FROM user_tokens WHERE user_id=$1
                               AND login_provider='Drover' AND name='PasswordReset' AND value=$2""",
                            user,
                            stored,
                        )
                    else:
                        await work.connection.execute(
                            """UPDATE user_tokens SET value=$3 WHERE user_id=$1
                               AND login_provider='Drover' AND name='PasswordReset' AND value=$2""",
                            user,
                            stored,
                            f"{expires}:{attempts + 1}:{salt.hex().upper()}:{digest}",
                        )
                    await work.commit()
                raise Problem(
                    400,
                    "The reset code is not right, has been used, or has run out. Ask the operator for a new one.",
                )
            await work.connection.execute(
                """DELETE FROM user_tokens WHERE user_id=$1 AND login_provider='Drover'
                   AND name='PasswordReset'""",
                user,
            )
            await work.connection.execute(
                """UPDATE users SET password_hash=$1,security_stamp=$2,concurrency_stamp=$3,
                   access_failed_count=0,lockout_end=NULL,known_browser_access_failed_count=0,
                   known_browser_lockout_end=NULL WHERE id=$4""",
                hashed,
                secrets.token_hex(20).upper(),
                str(uuid4()),
                user,
            )
            await work.connection.execute("DELETE FROM user_sessions")
            await _announce_ended(work, user)
            await work.commit()


def _reset_digest(code: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", code.encode(), salt, _RESET_ITERATIONS, 32).hex().upper()


def _reset_record(stored: str | None) -> tuple[int, int, bytes, str]:
    try:
        expires_text, attempts_text, salt_text, digest = (stored or "").split(":")
        if (
            not expires_text.isascii()
            or not expires_text.isdecimal()
            or len(expires_text) > 12
            or not attempts_text.isascii()
            or not attempts_text.isdecimal()
            or len(attempts_text) > 2
            or len(salt_text) != 32
            or len(digest) != 64
        ):
            raise ValueError
        salt = bytes.fromhex(salt_text)
        return int(expires_text), int(attempts_text), salt, digest
    except ValueError:
        return 0, _RESET_ATTEMPTS, _RESET_DECOY_SALT, "0" * 64
