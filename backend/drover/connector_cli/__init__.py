"""The local connector command line program and its library."""

from drover.connector_cli.api import ConnectorApi
from drover.connector_cli.cli import USAGE, CliArguments, parse_arguments
from drover.connector_cli.errors import (
    CliUsageError,
    ConnectorRefusedError,
    ConnectorRemovedError,
    JobCancelledError,
)
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.http import NOT_SECURE_SENTENCE, check_origin
from drover.connector_cli.local_jobs import LocalJobs
from drover.connector_cli.local_process import is_secret_name, platform_name, run_command
from drover.connector_cli.loop import ConnectorLoop
from drover.connector_cli.models import (
    CliSettings,
    ConnectorCredential,
    ConnectorFolder,
    ConnectorSettings,
    JobAssignment,
    JobOutcome,
)
from drover.connector_cli.screens import (
    NO_SCREEN_SENTENCE,
    ROUTINE_SCREEN_SENTENCE,
    ScreenCaller,
    ScreenHost,
)
from drover.connector_cli.store import FileTokenStore

__all__ = [
    "NOT_SECURE_SENTENCE",
    "NO_SCREEN_SENTENCE",
    "ROUTINE_SCREEN_SENTENCE",
    "USAGE",
    "CliArguments",
    "CliSettings",
    "CliUsageError",
    "ConnectorApi",
    "ConnectorCredential",
    "ConnectorFolder",
    "ConnectorLoop",
    "ConnectorRefusedError",
    "ConnectorRemovedError",
    "ConnectorSettings",
    "FileTokenStore",
    "FolderGuard",
    "JobAssignment",
    "JobCancelledError",
    "JobOutcome",
    "LocalJobs",
    "ScreenCaller",
    "ScreenHost",
    "check_origin",
    "is_secret_name",
    "parse_arguments",
    "platform_name",
    "run_command",
]
