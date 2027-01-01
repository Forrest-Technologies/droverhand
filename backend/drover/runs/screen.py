"""Screen access held by a pending human decision."""

from uuid import UUID

from drover.data import TenantWork

# sys.claim_runs needs this lock exclusively to recover an abandoned claim.
# Screen typing and a private card can each hold it in shared mode.
RUN_CLAIM_SEED = 4923084574618157069
HANDOVERS = frozenset({"computer.handover", "computer_handover"})
SECRET_REQUESTS = frozenset({"computer.ask_secret", "computer_ask_secret"})


async def release_screen(work: TenantWork, run: UUID, answered: UUID) -> None:
    await refresh_wait_reason(work, run, answered)


async def refresh_wait_reason(work: TenantWork, run: UUID, answered: UUID | None = None) -> None:
    """A screen reservation takes precedence over a private card until handback."""
    await work.connection.execute(
        """UPDATE runs SET status_reason=CASE
             WHEN EXISTS(SELECT FROM tool_calls WHERE run_id=$1 AND id IS DISTINCT FROM $2
                 AND status IN ('pending_approval','claimed') AND tool_name=ANY($3::text[]))
               THEN 'awaiting_takeover'
             WHEN EXISTS(SELECT FROM tool_calls WHERE run_id=$1 AND status='claimed'
                 AND tool_name='conversation_request_input') THEN 'awaiting_input'
             ELSE 'awaiting_approval' END
           WHERE id=$1 AND status='waiting'""",
        run,
        answered,
        list(HANDOVERS | SECRET_REQUESTS),
    )
