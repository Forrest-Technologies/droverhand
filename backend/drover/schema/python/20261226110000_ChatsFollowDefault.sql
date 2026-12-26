-- Your chats took the default model once, when the first one started. Bring them to the default there is
-- now, which every later save of the bot defaults does too.
-- The owner runs this with no space set, so forced row security would hide every row from it.
ALTER TABLE bots NO FORCE ROW LEVEL SECURITY;
ALTER TABLE spaces NO FORCE ROW LEVEL SECURITY;
ALTER TABLE model_connections NO FORCE ROW LEVEL SECURITY;

UPDATE bots b SET model_connection_id = c.id, model = s.settings #>> '{bot_defaults,model}'
  FROM spaces s JOIN model_connections c ON c.space_id = s.id
    AND c.id::text = s.settings #>> '{bot_defaults,model_connection_id}'
  WHERE b.is_chat_host AND b.space_id = s.id AND c.status <> 'disabled'
    AND s.settings #>> '{bot_defaults,model}' <> '' AND NOT s.settings ? 'chats';

ALTER TABLE model_connections FORCE ROW LEVEL SECURITY;
ALTER TABLE spaces FORCE ROW LEVEL SECURITY;
ALTER TABLE bots FORCE ROW LEVEL SECURITY;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261226110000_ChatsFollowDefault')
    ON CONFLICT (migration_id) DO NOTHING;
