# 0072. Mem0 is the memory service that ships

- Status: Accepted
- Date: 2026-12-26
- Source: owner decision in the Wave 67 plan, and issues #2099 and #2100.

## Context

A memory service had to be found, run and connected by the operator, so most servers had none. The Wave 67 plan makes Mem0 part of every install: it starts with the stack, with nothing to edit and no secret to type.

Mem0 2.2.1 is Apache-2.0, but its own server does not fit here:

- It uses `psycopg`, which is LGPL, and its client packages bring `certifi` and `tqdm`, which are MPL. Neither may ship in a serving image ([05-dependencies](../architecture/05-dependencies.md)).
- Deleting a memory leaves its text in the history file, the words in the last messages of the conversation, and names in the entity collection.
- It sends telemetry unless told not to, and has routes to reset it, change its configuration and sign up.

## Decision

**DroverHand runs Mem0's engine in a small server of its own**, `backend/mem0/`. Mem0's `Memory` class extracts facts from a conversation and ranks them for a question, unchanged and at a pinned version. The server gives it three things in place of its own: the model calls, the store, and a history that keeps nothing.

**No package that we may not ship is installed.** `httpx`, `requests`, `posthog`, `qdrant-client`, `openai`, `protobuf` and `sqlalchemy` are left out of the lock. Mem0 names four of them when it is imported, for its cloud client, its telemetry and a store we do not use. Stand-ins take their place and raise when they are used. The store uses `asyncpg`, as the rest of DroverHand does.

**Text is kept in two tables and nowhere else.** `turns` holds what was said until its facts are taken out, then only a hash, so a turn sent twice is stored once. `facts` holds the facts. Forgetting deletes from both in one transaction, and facts that are being taken out at that moment are then not kept. As with everything DroverHand deletes, PostgreSQL reuses the freed space on its own schedule.

**Every fact belongs to one person, one bot and one conversation.** Extraction sees only what the same conversation taught. A recall names the bots and the conversations it may read.

**It is closed in.** It has its own login and database, and neither side can connect to the other's. In Docker Compose it has no way to the internet and no port on the host. It calls models only through the private address of the API ([Memory models](../self-hosting.md#memory-models)) and holds no provider key.

**Nothing waits for it.** DroverHand starts and answers without it.

## Consequences

- A new version of Mem0 may need another package or call the store in another way. The tests in `backend/mem0/tests` run the real package and fail then.
- Mem0's search by names and by exact words needs a language package that is not installed. Facts are ranked by meaning alone.
- Words wait up to seven days for a model. After that they are dropped.
- Another embedding model makes the vectors again from the kept facts. The conversations are not read again.

## Alternatives

- **Mem0's own server with a patch.** It needs an approval for LGPL, and each release could bring back a place where text stays.
- **A profile that is off by default.** Then most servers have no memory service, which is how it was.
- **Our own extraction.** It would have to be tuned and kept up. Mem0's is the part worth having.
