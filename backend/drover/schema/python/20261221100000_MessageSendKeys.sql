-- One person's identity for a deliberate chat send. A transparent replay of the
-- same POST finds this row and returns the original authorized result. The key
-- stays private to its sender: thread_id and message_id are plain columns, like
-- thread_reads and memories, because a key to threads would have to carry the
-- thread audience and sharing a conversation would then share the sender's keys.
-- The row outlives a deleted message so a replay cannot create a second effect.
-- Every statement can run again.

CREATE TABLE IF NOT EXISTS message_send_keys (
    space_id uuid NOT NULL,
    audience_user_id uuid NOT NULL,
    thread_id uuid NOT NULL,
    request_key uuid NOT NULL,
    payload_hash bytea NOT NULL,
    message_id uuid NOT NULL,
    run_id uuid NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT (now()),
    CONSTRAINT pk_message_send_keys PRIMARY KEY (space_id, audience_user_id, thread_id, request_key),
    CONSTRAINT ck_message_send_keys_one_person CHECK (audience_user_id <> '00000000-0000-0000-0000-000000000000'::uuid),
    CONSTRAINT ck_message_send_keys_payload_hash CHECK (octet_length(payload_hash) = 32),
    CONSTRAINT fk_message_send_keys_runs_space_id_run_id FOREIGN KEY (space_id, run_id) REFERENCES runs (space_id, id) ON DELETE RESTRICT
);

ALTER TABLE message_send_keys ENABLE ROW LEVEL SECURITY;

ALTER TABLE message_send_keys FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS space_isolation ON message_send_keys;

CREATE POLICY space_isolation ON message_send_keys FOR ALL
  USING (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());

DROP POLICY IF EXISTS audience ON message_send_keys;

CREATE POLICY audience ON message_send_keys AS RESTRICTIVE FOR ALL
  USING (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));

DROP POLICY IF EXISTS one_person ON message_send_keys;

CREATE POLICY one_person ON message_send_keys AS RESTRICTIVE FOR ALL
  USING (audience_user_id = sys.current_user_id())
  WITH CHECK (audience_user_id = sys.current_user_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON message_send_keys TO drover_app;

INSERT INTO sys.python_migrations (migration_id) VALUES ('20261221100000_MessageSendKeys')
    ON CONFLICT (migration_id) DO NOTHING;
