"""The output.write built-in: a named document or board the person can reopen."""

from drover.agents import ToolOutcome
from drover.data import TenantWork
from drover.http import Problem
from drover.pages.store import write_output
from drover.worker.ledger import Claim


async def write(work: TenantWork, claim: Claim, args: dict[str, object]) -> ToolOutcome:
    keep = args.get("keep")
    if keep is None:
        keep = True
    if not isinstance(keep, bool):
        return ToolOutcome({"error": "keep is true or false."}, True)
    text = args.get("text")
    if text is not None and not isinstance(text, str):
        return ToolOutcome({"error": "The page text must be words."}, True)
    try:
        saved = await write_output(
            work.connection,
            space=claim.space,
            thread=claim.thread,
            bot=claim.bot,
            audience=claim.audience,
            name=str(args.get("name") or ""),
            title=str(args.get("title") or ""),
            kind=str(args.get("kind") or ""),
            text=text if isinstance(text, str) else None,
            figures=args.get("figures"),
            reads=args.get("reads"),
            keep=keep,
        )
    except Problem as problem:
        return ToolOutcome({"error": problem.title}, True)
    return ToolOutcome(saved)
