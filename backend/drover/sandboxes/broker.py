"""Shared broker facade used by HTTP controls and worker tool execution."""

from dataclasses import dataclass, field
from uuid import UUID

from drover.data import DatabasePool
from drover.git.command import GitCommands
from drover.policy import Policy
from drover.sandboxes.protocol import SandboxProvider
from drover.sandboxes.runtime import SandboxRuntime
from drover.vault import Vault


@dataclass(frozen=True, slots=True)
class SandboxBroker:
    pool: DatabasePool
    vault: Vault
    provider: SandboxProvider | None
    policy: Policy
    git: GitCommands = field(default_factory=GitCommands, compare=False)

    def for_user(self, space_id: UUID, user_id: UUID) -> SandboxRuntime:
        return SandboxRuntime(
            self.pool,
            self.vault,
            self.provider,
            self.policy,
            space_id,
            user_id,
            git=self.git,
        )

    def for_run(self, space_id: UUID, user_id: UUID) -> SandboxRuntime:
        """The runtime a run's own work uses: the bot itself, in the worker process."""
        return SandboxRuntime(
            self.pool,
            self.vault,
            self.provider,
            self.policy,
            space_id,
            user_id,
            of_a_run=True,
            git=self.git,
        )

    async def run(
        self, space_id: UUID, user_id: UUID, bot_id: UUID, command: str
    ) -> dict[str, object]:
        """Worker-facing command entry with the same broker and policy as direct controls."""
        return await self.for_user(space_id, user_id).run(bot_id, command)
