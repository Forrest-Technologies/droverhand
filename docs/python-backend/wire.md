# Backend contract checks

Compare both servers with the same synthetic requests. Preserve existing routes and media types. Space paths below use the prefix `/api/spaces/{spaceId}`.

1. Preserve cookie antiforgery validation, including XSRF-TOKEN and X-XSRF-TOKEN. POST /api/native/session requires cookie authentication. POST /api/native/refresh uses the explicit refresh credential. Test expiry, revocation and concurrent refresh.
2. PUT /bots/{botId}/main-thread, then POST /threads/{threadId}/messages. Match Drover.Contracts/Threads/SendMessageRequest including files, quotes, references and card answers. Preserve UTF-16 span semantics with emoji fixtures. Default busy behavior is steer, queue is explicit. The response contains message and run, possibly the already active run. Compare stored effects after a dropped response.
3. GET /runs/{runId}/events with the root ID. Verify incremental UTF-8 SSE delivery and comment heartbeats. The id is the root sequence. The event is the type. The data contains seq, runId, type, data and createdAt. Inner data is JSON **text**. Keep the decimal cursor lossless. Last-Event-ID wins over ?after=. Test a malformed header (400), invisible run (404), expiry mid-stream and proxies that buffer. Verify ordered replay after disconnect and worker restart. Child terminal events must leave the root stream active. Compare terminal status and lastEventSeq with GET /runs/{runId}. A disconnect never cancels a job.
4. GET /stream carries per-user signals without replay IDs. Never emit the client-only reconnected signal. Read GET /runs/waiting and submit POST /tool-calls/{toolCallId}/decision with approved and optional reason. Preserve takeover, handback, explicit run cancel and retry as separate commands. Test concurrent decisions. Keep voice and cellular WebSockets, uploads, redirects, connector authentication and binary flows separate.
5. Supply versioned schemas and redacted synthetic success and failure traces. Compare Drover.Contracts/Runs with actual server frames.

## Optional AG-UI adapter

[Microsoft's integration](https://learn.microsoft.com/en-us/agent-framework/integrations/ag-ui/) translates framework activity into [AG-UI events](https://docs.ag-ui.com/concepts/events). SSE alone does not implement AG-UI. Add a versioned adapter only for a demonstrated consumer. Feed it the same authorized persisted events. Emit one RUN_STARTED per logical root, even if cancelled before claim. Treat repeated run.started after recovery as attempts and child starts as nested activity. Correlate tool IDs, preserve failure versus cancellation and expose waits, child IDs, discards, usage and decisions via documented extensions.

In the server projection, key partial content by messageId and partIndex. Bracket only text deltas as text. Keep authorized reasoning separate. Retract partial output on step.discarded and replace it with canonical content on message.completed. Test both across reconnects. Preserve source sequence plus fragment index if one event expands. Test replay from every fragment and full state reconstruction. Filter payloads by audience before projection.

Route every command through existing services. Reject client-supplied identity, tool authority, invented history and unvalidated state patches. Never expose a raw framework execution endpoint or treat a client tool result as authorization. Keep Drover's API available for all non-agent features.

## Side-by-side reference reads and writes

Run the optional comparison from `backend` with a trusted Release build of the
planning branch's server, a .NET 11 SDK and the existing disposable PostgreSQL
test connection in Npgsql format. Point the two paths at that build and SDK.

```sh
export DROVER_REFERENCE_SERVER=/absolute/path/to/reference/src/Drover.Server
export DROVER_REFERENCE_DOTNET=/absolute/path/to/dotnet
uv run --locked pytest -q tests/reference_server.py --tb=short
```

The test builds a temporary loopback host from the reference server registrations
and API mappings. It skips startup migrations, hosted jobs and client files. It
creates a private test database, a synthetic account and an uncredentialed model
and bot. Both implementations read the same rows under the application role.
The reference uses browser sign-in and the Python app uses a bearer session.
The harness compares 44 successful reads including object keys, values, null
omission, and array ordering. JSON numbers compare by value and remain distinct
from booleans and strings. Nine PUT cases cover account style and appearance,
space instructions and bot defaults, and initiative pause and resume. These
include two rejected updates. Both servers read back the changes. After a
successful reference write, the test restores a contrasting value before
Python performs its write, so an ignored update cannot pass by accident.

The project fixture creates a project on each server, verifies the Location
header and UUID version, and compares both servers' reads of the same row.
The other server edits the project, clears its bot list, deletes it, and
checks missing-resource responses on both servers. Generated identities and
creation times differ across creations. The fixture compares stored timestamps
on the same row and checks the remaining fields across creations.

The thread fixture reopens a main thread on the other server and verifies
side chats before, during and after project assignment. It compares account,
bot and project lists, individual conversations, empty message history,
tool events and summary responses. A synthetic failed run verifies that marking
a thread seen clears the failure indicator while retaining the cause and limit.
A wait without a pending approval must not prompt the person to act.

Both servers accept an initial message, a steering message and a queued
message in separate conversations. Compare each accepted response after
checking generated IDs and timestamps, then compare both readers on each
persisted conversation. Check the message list, page, thread and run, including
which pending messages can be steered. One intentional correction is pinned
in the test. The reference returns lastEventSeq 0 on the first send and 1
on the subsequent read. Python immediately reports the committed sequence 1.
Replay starts at the last event the client actually processed.

Each server cancels its queued root and both re-read the terminal state.
Compare the completed SSE replay and its event IDs with and without a
Last-Event-ID header, including a conflicting query cursor and rejection of
a negative cursor. Check the empty 400 response for malformed query values
and the problem document for an unknown stream. Compare decoded outer
envelopes while keeping the inner data as JSON text.

Exercise retries after deleting retained events in the disposable database.
The newest failed root remains eligible. A stale retry and writes to a
delegated conversation must return matching conflict documents. As on the
first send, Python reports the committed event sequence on a successful retry.

With two pending secret requests, verify that ordinary approval fails,
each cancellation records an untyped result, and a duplicate decision
fails. The first cancellation leaves the screen reserved. The second
releases it.

Exercise each server's decision endpoint with two folder calls for a
synthetic paired computer. A denial settles both calls without saving
permission. An approval settles both and saves one folder permission.
Compare both servers' reads after each decision. No computer receives a
job during this comparison.

The Python integration tests separately exercise screen consent, shared
routines, revocation at dispatch and a call held by an independent rule.
An approval for a private conversation cannot authorize shared work.
A folder approval cannot authorize screen use. A call held by a rule
retains its own card when another call receives permission.

This fixture covers one owner and one bot. It excludes
long-lived streams, provider calls, and latency. The default suite separately checks successful HTTP
exchanges against the exported contracts. Its coverage report counts route
observations by status. A refusal proves only the refusal case.

## API and worker relays

The worker queues connector jobs in PostgreSQL. The API claims and completes them. Each process shares one on-demand listener per database pool when the pool has at least four connections. Notifications carry only a connector ID or a job ID. Every wake causes a new tenant-scoped database read. A missing notification, or a smaller pool, falls back to polling at most five seconds apart during a wait. The worker consumes a finished result atomically. Polls leave pending rows available to concurrent claims.

For connector screenshots and cellular calls, run the API and worker under the same service UID. Mount a shared private runtime directory owned by that UID with mode `0700`. Set both processes to the same absolute paths, for example `DROVER_PICTURE_SOCKET=/run/drover/pictures.sock` and `DROVER_CELLULAR_SOCKET=/run/drover/cellular.sock`. Use distinct paths under 100 bytes. The API owns the listeners with mode `0600`. Allow one API listener per path. A different API replica cannot serve frames held in another process.

Pictures stay in API memory for up to ten minutes with a 4 MiB limit per frame and 64 MiB total. The worker must match the space, user, tool call and connector job. The database result identifies picture availability without carrying the frame. Without the relay the worker cannot retrieve a remote frame. Cellular calls additionally require a vault and enabled phone policy.
