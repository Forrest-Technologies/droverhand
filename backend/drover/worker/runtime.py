"""Compose the production model, framework checkpoint and durable tool governor."""

import asyncio
from collections.abc import AsyncIterator

import asyncpg

from drover.accounts.preferences import load_instructions
from drover.agents import (
    AgentEvent,
    AgentRuntime,
    CanonicalMessage,
    PostgresCanonicalHistory,
    RunRequest,
    SessionKey,
    TextPart,
)
from drover.agents.attachments import hydrate_documents
from drover.agents.events import ReasoningDelta, RunFinished, TextDelta, UsageRecorded
from drover.agents.images import ImageBudget, ImagePermissionCheck, hydrate_user_images
from drover.data import DatabasePool
from drover.decisions.service import Decisions
from drover.files.settings import FileSettings
from drover.limits import Selection
from drover.models.catalog import project
from drover.models.discovery import provider_config
from drover.policy import DEFAULT, Policy
from drover.providers import ProviderClientFactory
from drover.push.jobs import PushQueue
from drover.rules.runtime import RuleRuntime
from drover.rules.suggestions import RuleSuggestions
from drover.sandboxes import SandboxBroker
from drover.signins import load_signed_in_provider
from drover.vault import Vault
from drover.worker.execute import Runner, StagedSession, Terminal
from drover.worker.feed import MemoryFeed
from drover.worker.guardrails import counters, enabled, guarded_history, safe_text
from drover.worker.ledger import Claim, LeaseLost
from drover.worker.meter import Meter, MeteredUsage
from drover.worker.notes import recall
from drover.worker.summaries import ConversationSummarizer
from drover.worker.tools import Governor


class Runtime:
    def __init__(self, pool: DatabasePool, vault: Vault, policy: Policy = DEFAULT) -> None:
        self.pool = pool
        self.vault = vault
        self.policy = policy
        self.sandbox: SandboxBroker | None = None
        self.memory: MemoryFeed | None = None
        self.suggestions = RuleSuggestions(pool, policy, vault)
        self.summaries = ConversationSummarizer(pool, vault, policy)

    async def _run_child(self, claim: Claim) -> None:
        await Runner(
            self.pool,
            self.execute,
            self.policy,
            sandbox=self.sandbox,
            after_complete=self.summaries.summarize,
        ).run(claim)

    async def execute(self, claim: Claim) -> AsyncIterator[AgentEvent]:
        self.suggestions.screen_later(claim.space, claim.user, claim.run)
        service = Decisions(
            self.pool, self.policy, self.vault, claim.space, claim.user, claim=claim
        )
        governor = Governor(
            self.pool, claim, self.policy, service, self._run_child, sandbox=self.sandbox
        )
        await governor.resume_children()
        async with claim.begin(self.pool) as work:
            db = work.connection
            run = await claim.lock(work)
            if (
                run["trigger"] not in {"message", "schedule", "initiative", "delegation"}
                or (run["trigger"] == "initiative" and not self.policy.enabled("AllowInitiative"))
                or run["cancel_requested_at"]
            ):
                raise ValueError("Unavailable run")
            row = await db.fetchrow(
                """SELECT c.*,coalesce(t.model,b.model) chosen_model,b.instructions,b.ignores_space_instructions,
                (SELECT instructions FROM projects WHERE id=t.project_id) project_instructions,
                (SELECT text FROM user_output_styles WHERE user_id=$3) AS style
                FROM threads t JOIN bots b ON b.id=t.bot_id AND b.status='active'
                JOIN model_connections c ON c.id=coalesce(t.model_connection_id,b.model_connection_id)
                JOIN memberships m ON m.space_id=t.space_id AND m.user_id=$3
                WHERE t.id=$1 AND b.id=$2""",
                claim.thread,
                claim.bot,
                claim.user,
            )
            if not row:
                raise ValueError("Bot unavailable")
            if not self.policy.offers(row["kind"]):
                raise ValueError("Unavailable provider")
            config = (
                None
                if row["auth_kind"] == "sign_in"
                else await provider_config(
                    work, claim.space, row, self.vault, row["chosen_model"], self.policy
                )
            )
            instructions = await load_instructions(work, claim.space)
            catalog = await db.fetchrow(
                "SELECT * FROM model_catalog WHERE model_connection_id=$1 AND model=$2",
                row["id"],
                row["chosen_model"],
            )
            catalog_view = project(catalog) if catalog else {}
            price = catalog_view.get("price", {})
            if not isinstance(price, dict):
                raise TypeError("Invalid model price")
            capabilities = catalog_view.get("capabilities", {})
            model_reads_images = (
                isinstance(capabilities, dict) and capabilities.get("vision") is True
            )
            selected = Selection.create(row["id"], row["chosen_model"], price)
            rules = await RuleRuntime(self.policy).load(work, claim.bot)
            counts = await counters(work, claim) if enabled(rules, "message_arrives") else {}
            memory = await recall(work, claim)
            await work.commit()
        prompt = [
            b.text
            for b in instructions.blocks or []
            if b.enabled and b.text and not row["ignores_space_instructions"]
        ]
        prompt.extend(
            [
                row["instructions"],
                memory,
                row["project_instructions"] or "",
                row["style"] or instructions.defaultStyle or "",
            ]
        )
        if self.memory:
            prompt.append(await self.memory.recall(claim))
        key = SessionKey(str(claim.space), str(claim.user), str(claim.thread), str(claim.bot))
        history = await PostgresCanonicalHistory(self.pool, key, str(claim.run)).load()
        messages = [CanonicalMessage("system", [TextPart(part)]) for part in prompt if part]
        settings = FileSettings.from_environment().constrained(self.policy)
        budget = ImageBudget() if model_reads_images else None
        opened, document_check = await hydrate_documents(
            self.pool,
            settings,
            history,
            space=claim.space,
            user=claim.user,
            thread=claim.thread,
            image_budget=budget,
        )
        guarded_messages = await guarded_history(rules, opened, counts, service)
        hydrated = await hydrate_user_images(
            self.pool,
            settings,
            self.policy,
            guarded_messages,
            space_id=claim.space,
            user_id=claim.user,
            thread_id=claim.thread,
            model_reads_images=model_reads_images,
            budget=budget,
        )
        messages.extend(hydrated)
        image_check = ImagePermissionCheck.for_messages(
            self.pool,
            space_id=claim.space,
            user_id=claim.user,
            thread_id=claim.thread,
            bot_id=claim.bot,
            connection_id=row["id"],
            model=row["chosen_model"],
            messages=hydrated,
        )
        tools, approvals = await governor.prepare()
        request = RunRequest(
            str(claim.run),
            key,
            messages,
            tools,
            approvals,
            [
                *(check for check in [image_check] if check is not None),
                *(check for check in [document_check] if check is not None),
                Meter(self.pool, claim, self.policy, selected),
            ],
        )
        provider = (
            ProviderClientFactory.create(config)
            if config
            else await load_signed_in_provider(
                self.pool,
                self.vault,
                self.policy,
                claim.space,
                claim.user,
                row["id"],
                row["chosen_model"],
            )
        )
        sessions = StagedSession(self.pool, fence=claim.lock)
        guarded = enabled(rules, "before_reply")
        buffered: list[str] = []
        size = 0
        async with provider as client:
            async for event in AgentRuntime().execute(request, client, governor, sessions):
                if guarded and isinstance(event, (ReasoningDelta, TextDelta)):
                    if isinstance(event, TextDelta):
                        size += len(event.text)
                        if size > 4_000_000:
                            raise ValueError("Output limit exceeded")
                        buffered.append(event.text)
                    continue
                if buffered and isinstance(event, RunFinished):
                    async with claim.begin(self.pool) as work:
                        await claim.lock(work)
                        counts = await counters(work, claim)
                    yield TextDelta(
                        await safe_text(rules, "".join(buffered), counts, service=service), None
                    )
                if isinstance(event, UsageRecorded):
                    yield MeteredUsage(
                        event.input_tokens,
                        event.output_tokens,
                        event.cached_input_tokens,
                        event.reasoning_tokens,
                        selected,
                    )
                else:
                    yield (
                        Terminal(event.outcome, sessions)
                        if isinstance(event, RunFinished)
                        else event
                    )

    async def serve(self, push: PushQueue | None = None) -> None:
        runner = Runner(
            self.pool,
            self.execute,
            self.policy,
            push,
            memory=self.memory,
            sandbox=self.sandbox,
            after_complete=self.summaries.summarize,
        )
        while True:
            try:
                if not await runner.run_one():
                    await asyncio.sleep(0.5)
            except LeaseLost:
                continue
            except (asyncpg.PostgresConnectionError, OSError, TimeoutError):
                await asyncio.sleep(2)
