"""Sandbox built-ins exist only while a provider can execute them."""

from __future__ import annotations

import hashlib
import json
from uuid import UUID, uuid4

from drover.catalog import Builtin
from drover.data import TenantWork
from drover.policy import Policy
from drover.sandboxes.protocol import SandboxProvider

SANDBOX_NAMES = (
    "sandbox.run",
    "sandbox.read_file",
    "sandbox.write_file",
    "sandbox.list_files",
    "sandbox.share_file",
)
COMPUTER_NAMES = (
    "computer.screenshot",
    "computer.click",
    "computer.type",
    "computer.key",
    "computer.scroll",
    "computer.handover",
    "computer.ask_secret",
)
ALL_SANDBOX_NAMES = SANDBOX_NAMES + COMPUTER_NAMES


def sandbox_tools(
    provider: SandboxProvider | None,
    policy: Policy,
) -> tuple[Builtin, ...]:
    if provider is None:
        return ()
    definitions = list(_sandbox_definitions())
    if provider.capabilities.desktop and policy.enabled("AllowDesktopSandboxes"):
        definitions.extend(_computer_definitions())
    return tuple(definitions)


async def ensure_sandbox_tools(
    work: TenantWork,
    space: UUID,
    provider: SandboxProvider | None,
    policy: Policy,
) -> tuple[Builtin, ...]:
    """Make the provider's current tools available without a schema migration."""
    definitions = sandbox_tools(provider, policy)
    available = {item.name for item in definitions}
    await work.connection.execute(
        """UPDATE tools SET state='missing',last_seen_at=now()
             WHERE source_kind='builtin' AND name=ANY($1::text[]) AND NOT(name=ANY($2::text[]))
               AND space_id=$3""",
        list(ALL_SANDBOX_NAMES),
        list(available),
        space,
    )
    for item in definitions:
        await work.connection.execute(
            """INSERT INTO tools
                 (id,space_id,source_kind,name,title,description,input_schema,definition_hash,
                  sensitivity,state,first_seen_at,last_seen_at)
               VALUES($1,$2,'builtin',$3,$4,$5,$6::jsonb,$7,$8,'available',now(),now())
               ON CONFLICT(space_id,tool_connection_id,name) DO UPDATE SET
                 title=excluded.title,description=excluded.description,
                 input_schema=excluded.input_schema,definition_hash=excluded.definition_hash,
                 sensitivity=excluded.sensitivity,state='available',last_seen_at=now()""",
            uuid4(),
            space,
            item.name,
            item.title,
            item.description,
            json.dumps(item.inputSchema, separators=(",", ":")),
            item.definitionHash,
            item.sensitivity.lower(),
        )
    return definitions


def _tool(
    name: str,
    title: str,
    description: str,
    schema: dict[str, object],
    sensitivity: str,
    *,
    always_asks: bool = False,
    idempotent: bool = False,
    holds_for_person: bool = False,
) -> Builtin:
    raw = json.dumps(schema, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(f"{name}\n{description}\n{raw}".encode()).hexdigest().upper()
    return Builtin(
        name=name,
        title=title,
        description=description,
        inputSchema=schema,
        definitionHash=digest,
        alwaysAsks=always_asks,
        isIdempotent=idempotent,
        holdsForAPerson=holds_for_person,
        risk="Risky",
        sensitivity=sensitivity,
        defaultAllow=False,
        topAsk=False,
    )


def _object(properties: dict[str, object], *required: str) -> dict[str, object]:
    return {"type": "object", "properties": properties, "required": list(required)}


def _sandbox_definitions() -> tuple[Builtin, ...]:
    environment = {
        "type": "string",
        "description": "Another bot's handle when this bot shares its sandbox.",
    }
    return (
        _tool(
            "sandbox.run",
            "Run a command",
            "Runs a bash command in this bot's isolated sandbox and returns its exit code and bounded output.",
            _object(
                {
                    "command": {"type": "string"},
                    "cwd": {"type": "string"},
                    "attachment_id": {
                        "type": "string",
                        "format": "uuid",
                        "description": "Copy one sent file from this conversation into "
                        "$HOME/data/<attachment_id> before running. Edits stay in the sandbox.",
                    },
                    "timeout_seconds": {"type": "integer", "minimum": 1},
                    "environment": environment,
                },
                "command",
            ),
            "Write",
        ),
        _tool(
            "sandbox.read_file",
            "Read a sandbox file",
            "Reads a bounded text file from this bot's sandbox.",
            _object({"path": {"type": "string"}, "environment": environment}, "path"),
            "Read",
        ),
        _tool(
            "sandbox.write_file",
            "Write a sandbox file",
            "Writes bounded text to a sandbox file, creating its folders and replacing the file.",
            _object(
                {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "environment": environment,
                },
                "path",
                "content",
            ),
            "Write",
        ),
        _tool(
            "sandbox.list_files",
            "List sandbox files",
            "Lists the files and folders directly inside one sandbox folder.",
            _object({"path": {"type": "string"}, "environment": environment}, "path"),
            "Read",
        ),
        _tool(
            "sandbox.share_file",
            "Share a sandbox file",
            "Shares one sandbox file into this conversation for the person to open or download.",
            _object(
                {
                    "path": {"type": "string"},
                    "caption": {"type": "string", "maxLength": 200},
                    "environment": environment,
                },
                "path",
            ),
            "Write",
            idempotent=True,
        ),
    )


def _computer_definitions() -> tuple[Builtin, ...]:
    point = {
        "x": {"type": "integer", "minimum": 0, "maximum": 1023},
        "y": {"type": "integer", "minimum": 0, "maximum": 767},
    }
    return (
        _tool(
            "computer.screenshot",
            "Take a screenshot",
            "Takes a bounded screenshot of this bot's live sandbox screen.",
            _object({"question": {"type": "string", "maxLength": 1000}}),
            "Read",
        ),
        _tool(
            "computer.click",
            "Click on the screen",
            "Moves the pointer to a point on the sandbox screen and clicks there.",
            _object(
                {
                    **point,
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "double": {"type": "boolean"},
                },
                "x",
                "y",
            ),
            "Write",
        ),
        _tool(
            "computer.type",
            "Type text",
            "Types plain text into the focused sandbox window. It never accepts a password.",
            _object({"text": {"type": "string", "minLength": 1, "maxLength": 2000}}, "text"),
            "Write",
        ),
        _tool(
            "computer.key",
            "Press keys",
            "Presses one to five supported keys together on the sandbox screen.",
            _object(
                {
                    "keys": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 5,
                        "items": {"type": "string"},
                    }
                },
                "keys",
            ),
            "Write",
        ),
        _tool(
            "computer.scroll",
            "Scroll the screen",
            "Scrolls the sandbox screen at the pointer or at a supplied point.",
            _object(
                {
                    "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                    "amount": {"type": "integer", "minimum": 1, "maximum": 20},
                    **point,
                },
                "direction",
            ),
            "Write",
        ),
        _tool(
            "computer.handover",
            "Ask a person to take over the screen",
            "Waits for the person to finish a private action on the sandbox screen.",
            _object({"reason": {"type": "string", "minLength": 1, "maxLength": 300}}, "reason"),
            "Read",
            always_asks=True,
            holds_for_person=True,
        ),
        _tool(
            "computer.ask_secret",
            "Ask for a secret to type on the screen",
            "Waits for one masked value through the private secret-input card and never exposes it to the model.",
            _object(
                {
                    "label": {"type": "string", "minLength": 1, "maxLength": 120},
                    **point,
                    "submit": {"type": "boolean"},
                },
                "label",
                "x",
                "y",
            ),
            "Write",
            always_asks=True,
            holds_for_person=True,
        ),
    )
