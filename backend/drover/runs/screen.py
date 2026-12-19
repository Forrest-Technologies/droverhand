"""Screen access held by a pending human decision."""

from uuid import UUID

from drover.data import TenantWork

HANDOVERS = frozenset({"computer.handover", "computer_handover"})
SECRET_REQUESTS = frozenset({"computer.ask_secret", "computer_ask_secret"})


async def release_screen(work: TenantWork, run: UUID, answered: UUID) -> None:
    """Keep the acting run's screen reserved until its last request is answered."""
    await work.connection.execute(
        """UPDATE runs SET status_reason='awaiting_approval'
           WHERE id=$1 AND status='waiting' AND status_reason='awaiting_takeover'
           AND NOT EXISTS(SELECT 1 FROM tool_calls WHERE run_id=$1 AND id<>$2
               AND status='pending_approval' AND tool_name=ANY($3::text[]))""",
        run,
        answered,
        list(HANDOVERS | SECRET_REQUESTS),
    )
