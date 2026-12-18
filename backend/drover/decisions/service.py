"""One decision connection per tenant. Never reuse credentials across endpoint changes."""

import json
import re
from decimal import Decimal
from uuid import UUID

import asyncpg
from pydantic import BaseModel, Field

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.decisions.client import KINDS, Client, Failure, probability
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.providers.transport import _validate_base_url
from drover.vault import Vault
from drover.worker.ledger import Claim


class Key(BaseModel):
    apiKey: str | None = Field(default=None, repr=False)


class Setup(Key):
    kind: str | None = None
    model: str | None = None
    account: str | None = None
    address: str | None = None
    inputPricePerMillion: Decimal | None = Field(default=None, ge=0, le=1_000_000)


def _key(value: str | None) -> str:
    key = (value or "").strip()
    if not 1 <= len(key) <= 512 or any(c.isspace() or not c.isprintable() for c in key):
        raise Problem(400, "Paste the key without spaces or line breaks.")
    return key


class Decisions:
    def __init__(
        self,
        pool: DatabasePool,
        policy: Policy,
        vault: Vault | None,
        space: UUID,
        user: UUID,
        *,
        claim: Claim | None = None,
    ) -> None:
        if claim and (claim.space != space or claim.user != user):
            raise ValueError("Decision principal mismatch")
        self.claim = claim
        self.policy, self.vault, self.space, self.user = policy, vault, space, user
        self.scope = TenantScope(pool.raw_pool, TenantContext(space, user))
        self.offered = {
            k: v
            for k, v in KINDS.items()
            if policy.values["DecisionModelKinds"] == "All"
            or k in policy.values["AllowedDecisionModelKinds"].split(", ")
        }

    def view(self, row: asyncpg.Record) -> dict[str, object]:
        kind = self.offered.get(row["kind"])
        return {
            "kind": row["kind"],
            "displayName": kind.title if kind else row["kind"],
            "address": row["address"],
            "account": row["account"],
            "model": row["model"],
            "hasKey": bool(row["key_secret_id"]),
            "status": row["status"],
            "testedAt": row["tested_at"],
            "lastError": row["last_error"],
            "inputPricePerMillion": float(row["input_price_per_million"])
            if row["input_price_per_million"] is not None
            else None,
        }

    async def settings(self, work: TenantWork, *, admin: bool = False) -> dict[str, object]:
        row = await work.connection.fetchrow(
            """SELECT s.settings,m.role FROM spaces s JOIN memberships m ON m.space_id=s.id
            WHERE s.id=$1 AND m.user_id=$2""",
            self.space,
            self.user,
        )
        if not row or (admin and row["role"] not in {"admin", "owner"}):
            raise Problem(403)
        return dict(json.loads(row["settings"]))

    async def state(self) -> dict[str, object]:
        async with self.scope.begin() as work:
            settings = await self.settings(work)
            row = await work.connection.fetchrow(
                "SELECT * FROM decision_connections WHERE space_id=$1", self.space
            )
            count = await work.connection.fetchval("""SELECT count(*) FROM bot_rules r WHERE enabled AND
                (bot_id IS NULL OR EXISTS(SELECT FROM bots b WHERE b.id=r.bot_id AND b.status<>'removed'))
                AND conditions @> '[{"kind":"judged"}]'::jsonb""")
            return {
                "connection": self.view(row) if row else None,
                "judgedRules": count,
                "kinds": [v.view(k) for k, v in self.offered.items()],
                "judgedRulesAllowed": self.policy.enabled("AllowJudgedRules"),
                "fastComputerUse": settings.get("fast_computer_use", False),
                "fastComputerUseAllowed": self.policy.enabled("AllowScreenPilot"),
            }

    async def change(self, body: Setup | Key | None) -> dict[str, object]:
        async with self.scope.begin() as work:
            db = work.connection
            await db.fetchval("SELECT id FROM spaces WHERE id=$1 FOR UPDATE", self.space)
            settings = await self.settings(work, admin=True)
            old = await db.fetchrow(
                "SELECT * FROM decision_connections WHERE space_id=$1 FOR UPDATE", self.space
            )
            old_key = old["key_secret_id"] if old else None
            uid = old["id"] if old else uuid7()
            new_key = None
            result = {}
            if isinstance(body, Setup):
                kind = (body.kind or "").strip()
                spec = self.offered.get(kind)
                model = (body.model or "").strip()
                if not spec or not 1 <= len(model) <= 200:
                    raise Problem(
                        400,
                        "Choose an available decision model and name it in up to 200 characters.",
                    )
                address = (body.address or "").strip() if spec.address == "address" else None
                account = (body.account or "").strip() if spec.address == "account" else None
                if account is not None and not re.fullmatch(r"[a-zA-Z0-9_-]{1,200}", account):
                    raise Problem(400, "Invalid account id.")
                if address is not None:
                    try:
                        if len(address) > 2048:
                            raise ValueError
                        parsed = _validate_base_url(
                            address,
                            self.policy.enabled("AllowPrivateAddresses")
                            and settings.get("allow_private_addresses") is not False,
                        )
                        if parsed.port == 0:
                            raise ValueError
                    except (ValueError, OSError):
                        raise Problem(
                            400, "Invalid or restricted decision server address."
                        ) from None
                if (body.apiKey or "").strip():
                    new_key = await self.store(work, _key(body.apiKey))
                elif old and (old["kind"], old["address"], old["account"]) == (
                    kind,
                    address,
                    account,
                ):
                    new_key = old_key
                if spec.required and not new_key:
                    raise Problem(400, "This provider needs a key.")
                row = await db.fetchrow(
                    """INSERT INTO decision_connections(id,space_id,kind,model,address,account,key_secret_id,status,input_price_per_million,created_by_user_id)
                    VALUES($1,$2,$3,$4,$5,$6,$7,'pending',$8,$9) ON CONFLICT(space_id) DO UPDATE SET kind=excluded.kind,model=excluded.model,
                    address=excluded.address,account=excluded.account,key_secret_id=excluded.key_secret_id,status='pending',tested_at=NULL,
                    last_error=NULL,input_price_per_million=excluded.input_price_per_million RETURNING *""",
                    uid,
                    self.space,
                    kind,
                    model,
                    address,
                    account,
                    new_key,
                    body.inputPricePerMillion,
                    self.user,
                )
                action = "connected"
            elif not old:
                raise Problem(404)
            elif body:
                new_key = await self.store(work, _key(body.apiKey))
                row = await db.fetchrow(
                    """UPDATE decision_connections SET key_secret_id=$2,status='pending',tested_at=NULL,last_error=NULL WHERE id=$1 RETURNING *""",
                    uid,
                    new_key,
                )
                action = "key_replaced"
            else:
                await db.execute("DELETE FROM decision_connections WHERE id=$1", uid)
                row = None
                action = "disconnected"
            if row:
                result = self.view(row)
            if old_key and old_key != new_key:
                await db.execute("DELETE FROM secrets WHERE id=$1 AND kind='decision_key'", old_key)
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id)
                VALUES($1,$2,'user',$3,$4,'decision_model',$5)""",
                uuid7(),
                self.space,
                self.user,
                "decision_model." + action,
                uid,
            )
            await work.commit()
            return result

    async def store(self, work: TenantWork, key: str) -> UUID:
        if not self.vault:
            raise Problem(503)
        return await self.vault.store(work, self.space, self.user, "decision_key", key)

    async def snapshot(self, *, test: bool = False) -> tuple[asyncpg.Record, Client] | None:
        async with self.scope.begin() as work:
            settings = await self.settings(work, admin=test)
            row = await work.connection.fetchrow(
                "SELECT *,xmin::text AS revision FROM decision_connections WHERE space_id=$1",
                self.space,
            )
            if (
                not row
                or row["kind"] not in self.offered
                or (not test and row["status"] != "ready")
            ):
                return None
            key = None
            if row["key_secret_id"]:
                if not self.vault:
                    raise Problem(503)
                key = await self.vault.reveal(
                    work, self.space, row["key_secret_id"], "decision_key"
                )
            return row, Client(
                row["kind"],
                row["address"],
                row["account"],
                row["model"],
                key,
                self.policy.enabled("AllowPrivateAddresses")
                and settings.get("allow_private_addresses") is not False,
            )

    async def ask_pilot(
        self,
        state: dict[str, str],
        questions: list[dict[str, object]],
        *,
        snapshot: tuple[asyncpg.Record, Client],
        picture: bytes | None,
    ) -> dict[str, object]:
        from drover.decisions.checks import record, reserve

        model, client = snapshot
        if self.claim is None or await reserve(self, model, pilot=True) is None:
            raise Failure("pilot inference unavailable")
        answer = await client.ask_metered(state, questions, picture=picture)
        await record(self, (), "pilot", None, model, answer.input_tokens, 0, {}, {})
        return answer.answers

    async def test(self) -> dict[str, object]:
        snapshot = await self.snapshot(test=True)
        if not snapshot:
            raise Problem(404)
        row, client = snapshot
        failure = None
        try:
            answers = await client.ask(
                {"text": "The sky on a clear day is blue."},
                [
                    {
                        "type": "noul",
                        "instructions": "Does the text say that the sky on a clear day is blue?",
                    }
                ],
            )
            if (probability(answers.get("q1")) or 0) < 0.5:
                raise Failure("rejected")
        except Failure as exc:
            failure = str(exc)
        message = "Connected." if not failure else "The decision model did not pass the test."
        async with self.scope.begin() as work:
            await self.settings(work, admin=True)
            saved = await work.connection.fetchrow(
                """UPDATE decision_connections SET tested_at=now(),
                status=CASE WHEN $3::text='retry_later' THEN status WHEN $3 IS NULL THEN 'ready' ELSE 'failed' END,
                last_error=CASE WHEN $3='retry_later' THEN last_error WHEN $3 IS NULL THEN NULL ELSE $4 END
                WHERE id=$1 AND xmin::text=$2 RETURNING *""",
                row["id"],
                row["revision"],
                failure,
                message,
            )
            if not saved:
                raise Problem(404)
            await work.commit()
        return {
            "succeeded": failure is None,
            "failure": failure,
            "message": message,
            "connection": self.view(saved),
        }
