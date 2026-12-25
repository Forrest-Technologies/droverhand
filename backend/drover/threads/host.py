"""The private side chats of a space share a fixed, non-editable host."""

from uuid import UUID

from drover.data import TenantWork
from drover.http import Problem
from drover.websearch.tool import configured, ensure_search_tool

CHAT_TOOLS = frozenset(
    {
        "memory.list",
        "memory.save",
        "memory.change",
        "memory.forget",
        "time.now",
        "web.search",
        "web.fetch",
        "image.create",
        "conversation.read",
        "conversation.search",
        "conversation.reply_to",
        "conversation.show",
    }
)


async def chat_model(work: TenantWork, excluding: UUID | None = None) -> tuple[UUID, str]:
    row = await work.connection.fetchrow(
        """SELECT c.id,choice.model
        FROM model_connections c JOIN spaces s ON s.id=c.space_id
        CROSS JOIN LATERAL (SELECT coalesce(
            CASE WHEN c.id::text=s.settings#>>'{bot_defaults,model_connection_id}'
                 THEN nullif(s.settings#>>'{bot_defaults,model}','') END,
            nullif(trim(c.default_model),''),
            (SELECT model FROM model_catalog WHERE model_connection_id=c.id
             AND state='available' AND NOT ('voice-only'=ANY(traits)) ORDER BY model LIMIT 1)) model) choice
        WHERE c.id IS DISTINCT FROM $1::uuid AND choice.model IS NOT NULL AND c.status<>'disabled'
        ORDER BY (c.id::text=s.settings#>>'{bot_defaults,model_connection_id}') DESC NULLS LAST,
            c.name,c.id LIMIT 1 FOR SHARE OF c""",
        excluding,
    )
    if not row or not row["model"]:
        if excluding:
            raise Problem(409, "Your chats use this connection. Connect another model first.")
        raise Problem(409, "Connect a model first.")
    return row["id"], row["model"]


async def chat_host(work: TenantWork, space: UUID) -> UUID:
    db = work.connection
    if not await db.fetchval("SELECT true FROM bots WHERE is_chat_host"):
        connection, model = await chat_model(work)
        await db.execute(
            """INSERT INTO bots(id,space_id,is_chat_host,name,handle,description_for_bots,
               instructions,model_connection_id,model,memory_settings,sandbox_policy,status,depth,
               accepts_bot_requests,initiative_allowed,suggest_rules,run_limits)
               SELECT $1,$1,true,'Your chats','@chats','','',$2,$3,'{"enabled":true}',
                      'none','active',0,false,false,false,
                      jsonb_strip_nulls(jsonb_build_object(
                         'max_steps',settings#>'{bot_defaults,max_steps}',
                         'max_tokens',settings#>'{bot_defaults,max_tokens}',
                         'max_delegations',settings#>'{bot_defaults,max_delegations}'))
               FROM spaces WHERE id=$1
               ON CONFLICT DO NOTHING""",
            space,
            connection,
            model,
        )
        await db.execute(
            "INSERT INTO bot_ancestors VALUES ($1,$1,$1,0) ON CONFLICT DO NOTHING", space
        )
    await ensure_search_tool(work, space, configured())
    await db.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
        SELECT space_id,$1,id,'allow','current' FROM tools WHERE source_kind='builtin'
        AND state='available' AND name=ANY($2::text[]) ORDER BY id ON CONFLICT DO NOTHING""",
        space,
        sorted(CHAT_TOOLS),
    )
    return space
