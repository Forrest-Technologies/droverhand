"""How the run engine paces itself. Names and defaults mirror the reference RunOptions."""

import math
from collections.abc import Mapping
from dataclasses import dataclass

# sys.claim_runs and every renewal write this lease; a lease nobody renews for this long lapses.
LEASE_SECONDS = 45.0


@dataclass(frozen=True, slots=True)
class RunOptions:
    workers: int = 8
    """How many root runs one worker process executes at once."""

    poll_interval: float = 5.0
    """Seconds between looks for work when no signal arrives. A lost signal costs this long."""

    claim_retry_delay: float = 2.0
    """Seconds before claiming again after a claim failed. Stopping ends the wait."""

    watch_interval: float = 1.0
    """Seconds between looks at a run's row for a cancel request or a lost lease."""

    lease_renew_interval: float = 15.0
    """Seconds between renewals of a held lease."""

    delta_flush_interval: float = 0.1
    """Seconds after which buffered model text is written even if the chunk is not full."""

    delta_flush_characters: int = 512
    """UTF-16 code units of buffered model text that are written at once."""

    summary_wanted_for_days: int = 30
    """Days a conversation's summary is kept up after a person last opened it. 0 is for good."""

    def __post_init__(self) -> None:
        intervals = (
            self.poll_interval,
            self.claim_retry_delay,
            self.watch_interval,
            self.lease_renew_interval,
            self.delta_flush_interval,
        )
        if (
            self.workers < 0
            or self.delta_flush_characters < 1
            or self.summary_wanted_for_days < 0
            or any(not math.isfinite(value) or value <= 0 for value in intervals)
        ):
            raise ValueError("Invalid run engine settings")

    @classmethod
    def load(cls, environ: Mapping[str, str]) -> "RunOptions":
        """Read Runs:Workers, Runs:PollSeconds and Runs:SummaryWantedForDays."""
        try:
            return cls(
                workers=int(environ.get("Runs__Workers", "8")),
                poll_interval=float(environ.get("Runs__PollSeconds", "5")),
                summary_wanted_for_days=int(environ.get("Runs__SummaryWantedForDays", "30")),
            )
        except ValueError:
            raise ValueError(
                "Invalid Runs__Workers, Runs__PollSeconds or Runs__SummaryWantedForDays"
            ) from None
