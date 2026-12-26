"""Expose only an active, locally enabled desktop session to its paired connector."""

from dataclasses import asdict, dataclass

from drover.connector_cli.models import JobOutcome
from drover.connector_cli.screens import NO_SCREEN_SENTENCE, ScreenCaller
from drover.desktop_screen.host import DesktopScreenHost
from drover.desktop_screen.models import ScreenCaller as DesktopCaller
from drover.desktop_screen.sentences import FAILED_SENTENCE


@dataclass(frozen=True, slots=True)
class DesktopConnector:
    host: DesktopScreenHost
    connector_id: str

    async def offered(self) -> dict[str, object] | None:
        jobs = self.host.jobs
        if jobs is None:
            return None
        item = await jobs.offered()
        return asdict(item) if self.host.jobs is jobs else None

    async def execute(self, kind: str, request: object, caller: ScreenCaller) -> JobOutcome:
        jobs = self.host.jobs
        if (
            jobs is None
            or caller.connector_id != self.connector_id
            or not isinstance(request, dict)
        ):
            return JobOutcome({"error": NO_SCREEN_SENTENCE}, True)
        person = DesktopCaller(caller.connector_id, caller.connector_name, caller.account_name)
        outcome = await jobs.do(kind, request, person)
        said = (outcome.result.get("error"), outcome.result.get("note"))
        self.host.look_at_permissions(after_a_failure=FAILED_SENTENCE in said)
        return JobOutcome(outcome.result, outcome.is_error, outcome.picture, outcome.frame)
