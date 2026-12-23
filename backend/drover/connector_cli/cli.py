"""drover-connector: pair a computer and run the jobs its person allows."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TextIO

import aiohttp

from drover.connector_cli.api import UNREACHABLE_SENTENCE, ConnectorApi
from drover.connector_cli.errors import (
    CliUsageError,
    ConnectorRefusedError,
    ConnectorRemovedError,
)
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.http import NOT_AN_ADDRESS_SENTENCE, check_origin, origin_host
from drover.connector_cli.local_process import platform_name, screen_shell
from drover.connector_cli.logger import TerminalLogger
from drover.connector_cli.loop import ConnectorLoop
from drover.connector_cli.models import (
    CliSettings,
    ConnectorFolder,
    ConnectorSettings,
)
from drover.connector_cli.screens import ScreenHost
from drover.connector_cli.store import (
    FileTokenStore,
    default_config_folder,
    delete_cli_settings,
    load_cli_settings,
    save_cli_settings,
)

VERSION: Final = "0.1.0"

USAGE: Final = """Pair this computer, run in the folder to share:
  drover-connector <server address> <code> [--folder <path>]... [--name <name>]
Start again later:
  drover-connector [--folder <path>]... [--allow-routines] [--allow-shared] [--allow-screen]
Disconnect this computer:
  drover-connector --disconnect

  --folder <path>     Offer another folder to the bots you allow.
  --name <name>       The name Drover shows for this computer (pairing only).
  --allow-routines    Let routines you set up use this computer while it runs.
  --allow-shared      Take work from conversations other people can write in.
  --allow-screen      Offer this computer's screen with interactive controls here.
  --disconnect        Remove this computer from Drover and forget its credential.
"""


@dataclass(frozen=True, slots=True)
class CliArguments:
    origin: str | None = None
    code: str | None = None
    name: str | None = None
    folders: tuple[str, ...] = ()
    allow_routines: bool = False
    allow_shared: bool = False
    disconnect: bool = False
    allow_screen: bool = False


def parse_arguments(args: list[str] | tuple[str, ...]) -> CliArguments:
    positional: list[str] = []
    folders: list[str] = []
    name: str | None = None
    allow_routines = False
    allow_shared = False
    disconnect = False
    allow_screen = False
    values = list(args)
    index = 0
    while index < len(values):
        option = values[index]
        if option == "--folder":
            index += 1
            if index >= len(values):
                raise CliUsageError("--folder needs a value.")
            folders.append(values[index])
        elif option == "--name":
            index += 1
            if index >= len(values):
                raise CliUsageError("--name needs a value.")
            name = values[index]
        elif option == "--allow-routines":
            allow_routines = True
        elif option == "--allow-shared":
            allow_shared = True
        elif option == "--allow-screen":
            allow_screen = True
        elif option == "--disconnect":
            disconnect = True
        elif option.startswith("--"):
            raise CliUsageError(f"{option} is not an option of drover-connector.")
        else:
            positional.append(option)
        index += 1

    if disconnect and (positional or folders or name is not None or allow_screen):
        raise CliUsageError("Give --disconnect on its own.")
    if len(positional) == 0:
        return CliArguments(
            folders=tuple(folders),
            allow_routines=allow_routines,
            allow_shared=allow_shared,
            disconnect=disconnect,
            allow_screen=allow_screen,
        )
    if len(positional) == 2:
        return CliArguments(
            origin=positional[0],
            code=positional[1],
            name=name,
            folders=tuple(folders),
            allow_routines=allow_routines,
            allow_shared=allow_shared,
            allow_screen=allow_screen,
        )
    raise CliUsageError("Give the server address and the code together, or neither.")


async def execute(
    arguments: CliArguments,
    terminal: TextIO,
    answers: TextIO,
    stop: asyncio.Event,
    *,
    config_folder: Path | None = None,
    screen: ScreenHost | None = None,
) -> int:
    if arguments.allow_screen:
        from drover.connector_cli.desktop import require_interactive_terminal

        require_interactive_terminal(terminal, answers)
    config = config_folder or default_config_folder()
    tokens = FileTokenStore(config / "credential.json")
    settings_path = config / "connector.json"
    saved = await load_cli_settings(settings_path)

    credential = await tokens.load()
    address = arguments.origin or (saved.origin if saved is not None else None)
    if arguments.disconnect and credential is not None:
        # A previous interruption may have left the token without a settings file.
        address = credential.origin
    if address is None:
        raise CliUsageError("This computer is not paired yet.")
    origin, refusal = check_origin(address)
    if origin is None:
        raise ConnectorRefusedError(refusal or NOT_AN_ADDRESS_SENTENCE)

    async with ConnectorApi(origin, tokens) as api:
        if arguments.disconnect:
            if credential is None:
                raise ConnectorRefusedError("This computer is not paired yet.")
            await api.remove_self()
            await delete_cli_settings(settings_path)
            terminal.write("Disconnected this computer from Drover.\n")
            terminal.flush()
            return 0

        if arguments.code is not None and credential is not None:
            raise ConnectorRefusedError("Disconnect the current pairing before pairing again.")
        candidates = list(saved.folders if saved is not None and arguments.code is None else ())
        if arguments.code is not None:
            candidates.append(os.getcwd())
        candidates.extend(arguments.folders)
        folders = _absolute_folders(candidates)

        guard = FolderGuard(
            [
                ConnectorFolder(
                    name=os.path.basename(path.rstrip("/\\")) or path,
                    path=path,
                )
                for path in folders
            ],
            str(config),
        )
        if arguments.code is not None:
            paired = await api.pair(
                arguments.code,
                arguments.name or socket.gethostname(),
                platform_name(),
                VERSION,
            )
            terminal.write(
                f'Paired as "{paired.connector_name}" for {paired.account_name} '
                f"in {paired.space_name} at {origin_host(origin)}.\n"
            )
            terminal.write(
                "Bots you allow there can run programs as you on this computer, "
                "and read and write in the offered folders.\n"
            )
            terminal.write("Start the connector now? [y/N] ")
            terminal.flush()
            answer = answers.readline().strip().upper()
            if answer not in {"Y", "YES"}:
                await api.remove_self()
                terminal.write("Not started. This computer was removed from Drover again.\n")
                terminal.flush()
                return 0

        await save_cli_settings(
            settings_path,
            CliSettings(origin=origin, folders=tuple(folder.path for folder in guard.folders)),
        )

        settings = ConnectorSettings(
            folders=guard.folders,
            agents=(),
            version=VERSION,
            allow_routines=arguments.allow_routines,
            allow_shared=arguments.allow_shared,
        )
        logger = TerminalLogger(terminal.write)
        offering = ", ".join(folder.path for folder in guard.folders)
        terminal.write(
            f"Connected to {origin_host(origin)}. Offering: {offering}. Ctrl+C stops it.\n"
        )
        terminal.flush()
        if arguments.allow_screen:
            from drover.connector_cli.desktop import DesktopSession, create_desktop_host

            paired_credential = await tokens.load()
            if paired_credential is None:
                raise ConnectorRefusedError("This computer is not paired yet.")
            session = DesktopSession(
                create_desktop_host(),
                connector_id=paired_credential.connector_id,
                user_id=paired_credential.account_name,
                terminal=terminal,
                answers=answers,
            )
            try:
                await session.open()
                await session.enable()

                def make_loop() -> ConnectorLoop:
                    return ConnectorLoop(
                        api,
                        settings,
                        guard,
                        tokens,
                        logger,
                        screen=session.bridge,
                        shell=screen_shell(),
                    )

                await session.run_loop(make_loop, stop)
            finally:
                await session.close()
            return 0
        loop = ConnectorLoop(api, settings, guard, tokens, logger, screen=screen)
        await loop.run(stop)
        return 0


async def run_async(
    argv: list[str] | tuple[str, ...],
    *,
    terminal: TextIO,
    errors: TextIO,
    answers: TextIO,
    stop: asyncio.Event,
    config_folder: Path | None = None,
    screen: ScreenHost | None = None,
) -> int:
    if list(argv) in (["--help"], ["-h"]):
        terminal.write(USAGE)
        terminal.flush()
        return 0
    if list(argv) == ["--version"]:
        terminal.write(f"drover-connector {VERSION}\n")
        terminal.flush()
        return 0
    try:
        arguments = parse_arguments(argv)
        return await execute(
            arguments,
            terminal,
            answers,
            stop,
            config_folder=config_folder,
            screen=screen,
        )
    except CliUsageError as usage:
        errors.write(f"{usage}\n\n{USAGE}")
        errors.flush()
        return 2
    except ConnectorRemovedError:
        errors.write(f"{ConnectorRemovedError.SENTENCE}\n")
        errors.flush()
        return 3
    except ConnectorRefusedError as refusal:
        errors.write(f"{refusal}\n")
        errors.flush()
        return 1
    except (aiohttp.ClientError, TimeoutError, OSError):
        errors.write(f"{UNREACHABLE_SENTENCE}\n")
        errors.flush()
        return 1


def _absolute_folders(candidates: list[str]) -> list[str]:
    folders: list[str] = []
    for candidate in candidates:
        full = os.path.abspath(candidate)
        if full not in folders:
            folders.append(full)
    return folders


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_main_async(list(sys.argv[1:] if argv is None else argv)))


async def _main_async(argv: list[str]) -> int:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []
    previous_handlers: list[tuple[signal.Signals, Any]] = []
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop.set)
            installed.append(signum)
        except (NotImplementedError, RuntimeError):
            previous = signal.getsignal(signum)

            def _stop(_signum: int, _frame: object) -> None:
                loop.call_soon_threadsafe(stop.set)

            signal.signal(signum, _stop)
            previous_handlers.append((signum, previous))
    try:
        return await run_async(
            argv,
            terminal=sys.stdout,
            errors=sys.stderr,
            answers=sys.stdin,
            stop=stop,
        )
    finally:
        for signum in installed:
            loop.remove_signal_handler(signum)
        for signum, previous in previous_handlers:
            signal.signal(signum, previous)
