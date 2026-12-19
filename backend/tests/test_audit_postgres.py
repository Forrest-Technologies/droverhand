"""Every change the audit log must hold is written with the change, in the shape it always had."""

from __future__ import annotations

import json
import secrets
from typing import Any

import asyncpg
from cryptography.fernet import Fernet
from test_connectors_postgres import _paired
from test_connectors_postgres import _seed as _seed_connector
from test_schedules_postgres import _add_person, _seed, _time_body

from drover import audit
from drover.accounts.credentials import Tickets
from drover.connectors.contracts import ConnectorBotsRequest
from drover.connectors.service import Connectors
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT
from drover.rules.store import RuleStore
from drover.rules.types import RuleBody, RuleCondition
from drover.schedules.contracts import (
    BotScheduleBody,
    RoutineCallAuthRequest,
    RoutineEventFilter,
)
from drover.schedules.service import Access, Schedules
from drover.vault import Vault
from drover.voice.protocols import PhoneCallRequest, PlacedPhoneCall
from drover.voice.tools import PhoneToolContext, PhoneToolHandlers, PreparedPhoneTool
from drover.worker.routines import routine


async def _entries(database: asyncpg.Connection[Any], prefix: str = "") -> list[dict[str, Any]]:
    rows = await database.fetch(
        """SELECT actor_kind,actor_id,action,target_kind,target_id,data::text data
           FROM audit_log WHERE action LIKE $1 ORDER BY ctid""",
        prefix + "%",
    )
    return [{**dict(row), "data": json.loads(row["data"])} for row in rows]


def _call_body(**extra: Any) -> BotScheduleBody:
    return BotScheduleBody(
        cron=None,
        timeZone=None,
        prompt="Read the payload.",
        threadMode="new_thread",
        enabled=True,
        trigger="call",
        **extra,
    )


def test_changes_keep_only_what_differs_and_null_for_a_missing_side() -> None:
    assert audit.changes(None, {"a": 1, "b": None}) == {"a": {"before": None, "after": 1}}
    assert audit.changes({"a": 1, "b": [1]}, {"a": 1, "b": [2]}) == {
        "b": {"before": [1], "after": [2]}
    }
    assert audit.changes({"a": 1}, None) == {"a": {"before": 1, "after": None}}


async def test_a_schedule_added_changed_and_removed_is_logged_with_before_and_after(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    service = Schedules(app_pool, DEFAULT)
    made = await service.create(access, bot, _time_body())
    assert made is not None
    changed = _time_body(enabled=False)
    changed.prompt = "Review the queue twice."
    assert await service.update(access, bot, made.id, changed) is not None
    assert await service.update(access, bot, made.id, changed) is not None, "nothing differs"
    assert await service.delete(access, bot, made.id)

    added, edited, removed = await _entries(database, "bot.schedule_")
    about = {"schedule_id": str(made.id)}
    assert added == {
        "actor_kind": "user",
        "actor_id": access.user_id,
        "action": "bot.schedule_added",
        "target_kind": "bot",
        "target_id": bot,
        "data": about
        | {
            "changes": {
                "trigger": {"before": None, "after": "time"},
                "cron": {"before": None, "after": "*/20 9-17 * * 1-5"},
                "time_zone": {"before": None, "after": "America/New_York"},
                "prompt": {"before": None, "after": "Review the queue."},
                "thread_mode": {"before": None, "after": "new_thread"},
                "enabled": {"before": None, "after": True},
                "accepting_calls": {"before": None, "after": True},
            }
        },
    }
    assert edited["action"] == "bot.schedule_changed" and edited["target_id"] == bot
    assert edited["data"] == about | {
        "changes": {
            "prompt": {"before": "Review the queue.", "after": "Review the queue twice."},
            "enabled": {"before": True, "after": False},
        }
    }
    assert removed["action"] == "bot.schedule_removed"
    assert removed["data"]["schedule_id"] == str(made.id)
    assert removed["data"]["changes"]["prompt"] == {
        "before": "Review the queue twice.",
        "after": None,
    }
    assert "max_calls_per_day" not in removed["data"]["changes"], "null on both sides"
    assert len(await _entries(database)) == 3


async def test_a_failed_schedule_change_leaves_no_entry(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    service = Schedules(app_pool, DEFAULT)
    scope = TenantScope(app_pool.raw_pool, TenantContext(access.space_id, access.user_id))
    async with scope.begin() as work:
        assert await service.create(access, bot, _time_body(), active=work) is not None
    assert await _entries(database) == [], "the entry rolls back with the schedule"
    assert not await database.fetchval("SELECT true FROM bot_schedules")


async def test_turning_a_routine_off_is_logged_once_for_the_owner_and_for_another_admin(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    other = await _add_person(database, access.space_id, "admin")
    admin = Access(access.space_id, other.user_id, "admin")
    service = Schedules(app_pool, DEFAULT)
    first = await service.create(access, bot, _time_body())
    second = await service.create(
        access,
        bot,
        BotScheduleBody(
            cron="5 3 * * *", timeZone="UTC", prompt="Tidy.", threadMode="new_thread", enabled=True
        ),
    )
    assert first is not None and second is not None

    assert await service.turn_off(access, first.id) is not None
    assert await service.turn_off(access, first.id) is not None, "already off"
    off = BotScheduleBody(
        cron="5 3 * * *", timeZone="UTC", prompt="Tidy.", threadMode="new_thread", enabled=False
    )
    assert await service.update(admin, bot, second.id, off) is not None
    assert await service.update(admin, bot, second.id, off) is not None

    mine, theirs = await _entries(database, "bot.schedule_changed")
    assert (mine["actor_id"], mine["target_id"]) == (access.user_id, bot)
    assert mine["data"] == {
        "schedule_id": str(first.id),
        "changes": {"enabled": {"before": True, "after": False}},
    }
    assert (theirs["actor_id"], theirs["target_id"]) == (other.user_id, bot)
    assert theirs["data"] == {
        "schedule_id": str(second.id),
        "changes": {"enabled": {"before": True, "after": False}},
    }


async def test_call_routine_switch_secret_filter_and_space_limit_are_logged_without_secrets(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    service = Schedules(app_pool, DEFAULT, Vault([secrets.token_bytes(32)]))
    plain = await service.create(access, bot, _call_body())
    signed = await service.create(
        access,
        bot,
        _call_body(
            callAuth=RoutineCallAuthRequest(
                preset="custom",
                signatureHeader="x-signature",
                signedContent="body",
                encoding="hex",
                keyEncoding="utf8",
            ),
            eventFilter=RoutineEventFilter(contains=["ship"]),
            maxCallsPerDay=4,
        ),
    )
    assert plain is not None and signed is not None
    assert plain.callSecret and signed.callSecret and plain.callPath and signed.callPath
    created = await _entries(database)
    assert [entry["action"] for entry in created] == [
        "bot.schedule_added",
        "routine.filter_changed",
        "bot.schedule_added",
    ]
    assert created[1]["target_id"] == bot
    assert created[1]["data"] == {"schedule_id": str(signed.id), "changes": {}}
    assert created[2]["data"]["changes"]["max_calls_per_day"] == {"before": None, "after": 4}

    assert await service.accepting(access, bot, plain.id, False) is not None
    assert await service.accepting(access, bot, plain.id, False) is not None, "no change"
    assert await service.accepting(access, bot, plain.id, True) is not None
    switches = await _entries(database, "routine.accepting_calls_changed")
    assert [entry["data"]["changes"]["accepting_calls"]["after"] for entry in switches] == [
        False,
        True,
    ]
    assert all(
        entry["target_id"] == bot and entry["data"]["schedule_id"] == str(plain.id)
        for entry in switches
    )

    replaced_plain = await service.replace_secret(access, bot, plain.id)
    replaced_signed = await service.replace_secret(access, bot, signed.id)
    assert replaced_plain is not None and replaced_signed is not None
    assert [
        (entry["action"], entry["data"])
        for entry in await _entries(database)
        if "secret_replaced" in entry["action"]
    ] == [
        ("bot.schedule_secret_replaced", {"schedule_id": str(plain.id), "changes": {}}),
        ("routine.secret_replaced", {"schedule_id": str(signed.id), "changes": {}}),
    ]

    narrower = _call_body(eventFilter=RoutineEventFilter(contains=["ship", "merge"]))
    assert await service.update(access, bot, signed.id, narrower) is not None
    assert await service.update(access, bot, signed.id, narrower) is not None, "same filter"
    assert len(await _entries(database, "routine.filter_changed")) == 2

    assert await service.set_space_call_limit(access, 7)
    assert await service.set_space_call_limit(access, 7), "no change"
    assert await service.set_space_call_limit(access, None)
    limits = await _entries(database, "space.routine_call_limit_changed")
    assert [(entry["target_kind"], entry["target_id"]) for entry in limits] == [
        ("space", access.space_id)
    ] * 2
    assert [entry["data"] for entry in limits] == [
        {"changes": {"max_calls_per_day": {"before": None, "after": 7}}},
        {"changes": {"max_calls_per_day": {"before": 7, "after": None}}},
    ]

    everything = json.dumps(await _entries(database), default=str)
    for hidden in (
        plain.callSecret,
        signed.callSecret,
        replaced_plain.callSecret,
        replaced_signed.callSecret,
        plain.callPath.rsplit("/", 1)[-1],
        signed.callPath.rsplit("/", 1)[-1],
    ):
        assert hidden and hidden not in everything


async def test_a_bots_own_routine_changes_name_the_bot_and_the_person_it_acted_for(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    space, user = access.space_id, access.user_id
    scope = TenantScope(app_pool.raw_pool, TenantContext(space, user))
    shape: dict[str, object] = {"prompt": "Check", "cron": "0 6 * * *", "time_zone": "UTC"}
    async with scope.begin() as work:
        made = await routine(
            work,
            app_pool,
            DEFAULT,
            space,
            user,
            bot,
            "routine.manage_own",
            {"operation": "add", "routine": shape},
        )
        assert not made.is_error and isinstance(made.result, dict)
        key = made.result["id"]
        later: list[dict[str, object]] = [
            {"operation": "change", "id": key, "routine": shape | {"cron": "0 22 * * *"}},
            {"operation": "remove", "id": key},
        ]
        for arguments in later:
            outcome = await routine(
                work, app_pool, DEFAULT, space, user, bot, "routine.manage_own", arguments
            )
            assert not outcome.is_error
        await work.commit()

    entries = await _entries(database, "bot.schedule_")
    assert [entry["action"] for entry in entries] == [
        "bot.schedule_added",
        "bot.schedule_changed",
        "bot.schedule_removed",
    ]
    assert all(
        entry["actor_kind"] == "bot"
        and entry["actor_id"] == bot
        and entry["data"]["for_user_id"] == str(user)
        for entry in entries
    )
    assert entries[1]["data"]["changes"] == {"cron": {"before": "0 6 * * *", "after": "0 22 * * *"}}


def _rule(name: str = "No shell", **extra: Any) -> RuleBody:
    values: dict[str, Any] = {
        "name": name,
        "enabled": True,
        "checkpoint": "before_tool",
        "effect": "block",
        "conditions": [RuleCondition(kind="tool_is", tools=["sandbox.run"])],
    }
    return RuleBody(**(values | extra))


def _condition(**values: Any) -> dict[str, object]:
    return {
        "kind": "tool_is",
        "tools": [],
        "tool_kinds": [],
        "argument": None,
        "entries": [],
        "pattern": None,
        "builtin": None,
        "from": None,
        "to": None,
        "weekdays": [],
        "time_zone": None,
        "counter": None,
        "limit": None,
        "statement": None,
        "min_confidence": None,
        "confidence": 0.8,
        "is_judged": False,
        "is_pattern": False,
    } | values


async def test_a_bots_rule_added_changed_and_removed_is_logged_with_before_and_after(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    store = RuleStore(DEFAULT)
    scope = TenantScope(app_pool.raw_pool, TenantContext(access.space_id, access.user_id))
    async with scope.begin() as work:
        rule = await store.save(work, bot_id=bot, body=_rule(), actor_user_id=access.user_id)
        await store.save(
            work,
            bot_id=bot,
            body=_rule("No shell at night", effect="ask"),
            actor_user_id=access.user_id,
            rule_id=rule,
        )
        await store.save(
            work,
            bot_id=bot,
            body=_rule("No shell at night", effect="ask"),
            actor_user_id=access.user_id,
            rule_id=rule,
        )
        assert await store.remove(work, bot_id=bot, rule_id=rule, actor_user_id=access.user_id)
        await work.commit()

    added, changed, removed = await _entries(database)
    conditions = [_condition(tools=["sandbox.run"])]
    assert added == {
        "actor_kind": "user",
        "actor_id": access.user_id,
        "action": "rule.added",
        "target_kind": "bot",
        "target_id": bot,
        "data": {
            "rule_id": str(rule),
            "changes": {
                "name": {"before": None, "after": "No shell"},
                "enabled": {"before": None, "after": True},
                "position": {"before": None, "after": 0},
                "checkpoint": {"before": None, "after": "before_tool"},
                "effect": {"before": None, "after": "block"},
                "conditions": {"before": None, "after": conditions},
            },
        },
    }
    assert (changed["action"], changed["target_kind"], changed["target_id"]) == (
        "rule.changed",
        "bot",
        bot,
    )
    assert changed["data"] == {
        "rule_id": str(rule),
        "changes": {
            "name": {"before": "No shell", "after": "No shell at night"},
            "effect": {"before": "block", "after": "ask"},
        },
    }
    assert removed["action"] == "rule.removed" and removed["target_id"] == bot
    assert removed["data"]["rule_id"] == str(rule)
    assert removed["data"]["changes"]["conditions"] == {"before": conditions, "after": None}
    assert removed["data"]["changes"]["position"] == {"before": 0, "after": None}


async def test_a_rule_a_bot_wrote_names_the_bot_and_keeps_who_manages_it(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    store = RuleStore(DEFAULT)
    scope = TenantScope(app_pool.raw_pool, TenantContext(access.space_id, access.user_id))
    async with scope.begin() as work:
        rule = await store.save(
            work,
            bot_id=bot,
            body=_rule(),
            actor_user_id=access.user_id,
            managing_bot_id=bot,
        )
        assert await store.remove(
            work, bot_id=bot, rule_id=rule, actor_user_id=access.user_id, managing_bot_id=bot
        )
        await work.commit()
    added, removed = await _entries(database)
    for entry in (added, removed):
        assert (entry["actor_kind"], entry["actor_id"]) == ("bot", bot)
        assert entry["data"]["for_user_id"] == str(access.user_id)
    assert added["data"]["changes"]["managing_bot_id"] == {"before": None, "after": str(bot)}


async def test_every_change_to_a_rule_for_all_bots_is_in_the_audit_log(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    store = RuleStore(DEFAULT)
    user = access.user_id
    scope = TenantScope(app_pool.raw_pool, TenantContext(access.space_id, user))
    async with scope.begin() as work:
        rule = await store.save(work, bot_id=None, body=_rule(), actor_user_id=user)
        await store.save(work, bot_id=None, body=_rule("Renamed"), actor_user_id=user, rule_id=rule)
        await store.set_space_rule(work, bot, rule, on=False, actor_user_id=user)
        await store.set_space_rule(work, bot, rule, on=False, actor_user_id=user)
        await store.set_space_rule(work, bot, rule, on=True, actor_user_id=user)
        await store.set_space_rule(work, bot, rule, on=False, actor_user_id=user)
        await store.save(
            work,
            bot_id=None,
            body=_rule("Renamed", locked=True),
            actor_user_id=user,
            rule_id=rule,
        )
        assert await store.remove(work, bot_id=None, rule_id=rule, actor_user_id=user)
        await work.commit()

    entries = await _entries(database)
    space = access.space_id
    assert [(e["action"], e["target_kind"], e["target_id"]) for e in entries] == [
        ("space_rule.added", "space", space),
        ("space_rule.changed", "space", space),
        ("space_rule.off_for_bot", "bot", bot),
        ("space_rule.on_for_bot", "bot", bot),
        ("space_rule.off_for_bot", "bot", bot),
        ("space_rule.changed", "space", space),
        ("space_rule.on_for_bot", "bot", bot),
        ("space_rule.removed", "space", space),
    ]
    assert all(entry["data"]["rule_id"] == str(rule) for entry in entries)
    assert all(entry["actor_id"] == user for entry in entries)
    assert entries[0]["data"]["changes"]["locked"] == {"before": None, "after": False}
    assert entries[0]["data"]["changes"]["off_for_bot_ids"] == {"before": None, "after": []}
    assert entries[1]["data"]["changes"] == {"name": {"before": "No shell", "after": "Renamed"}}
    assert entries[2]["data"] == {"rule_id": str(rule), "changes": {}}
    assert entries[5]["data"]["changes"] == {
        "locked": {"before": False, "after": True},
        "off_for_bot_ids": {"before": [str(bot)], "after": []},
    }
    assert entries[7]["data"]["changes"]["locked"] == {"before": True, "after": None}


async def test_choosing_which_bots_may_use_a_computer_is_logged_with_both_lists(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed_connector(database)
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    connector = paired.identity.connector_id
    service = Connectors(app_pool, DEFAULT)
    chosen = ConnectorBotsRequest(onlyChosenBots=True, botIds=[seed.bot])
    await service.set_bots(seed.space, seed.owner, connector, chosen)
    await service.set_bots(seed.space, seed.owner, connector, chosen)
    await service.set_bots(
        seed.space, seed.owner, connector, ConnectorBotsRequest(onlyChosenBots=False, botIds=[])
    )

    first, second = await _entries(database, "connector.bots_changed")
    for entry in (first, second):
        assert (entry["actor_kind"], entry["actor_id"]) == ("user", seed.owner)
        assert (entry["target_kind"], entry["target_id"]) == ("connector", connector)
    assert first["data"] == {
        "changes": {
            "only_chosen_bots": {"before": False, "after": True},
            "bot_ids": {"before": [], "after": [str(seed.bot)]},
        }
    }
    assert second["data"] == {
        "changes": {
            "only_chosen_bots": {"before": True, "after": False},
            "bot_ids": {"before": [str(seed.bot)], "after": []},
        }
    }


async def test_a_placed_phone_call_is_logged_for_the_bot_without_the_number_or_the_task(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed_connector(database)
    context = PhoneToolContext(
        seed.space, seed.owner, seed.owner, seed.bot, seed.thread, seed.run, seed.call, "test", 1
    )
    request = PhoneCallRequest("+15555550100", "Ask when the order ships.", None, 5, None)
    prepared = PreparedPhoneTool("phone.call", context, "bland", "Bland", None, request=request)
    handlers = PhoneToolHandlers(app_pool, Vault([secrets.token_bytes(32)]), DEFAULT, {})
    assert await handlers._record(prepared, PlacedPhoneCall("provider-call-1", "queued"))

    (entry,) = await _entries(database)
    call = await database.fetchval("SELECT id FROM phone_calls")
    assert entry == {
        "actor_kind": "bot",
        "actor_id": seed.bot,
        "action": "phone.call_placed",
        "target_kind": "phone_call",
        "target_id": call,
        "data": {
            "provider_kind": "bland",
            "provider_call_id": "provider-call-1",
            "changes": {},
            "for_user_id": str(seed.owner),
        },
    }
    assert "5555550100" not in json.dumps(entry, default=str)
