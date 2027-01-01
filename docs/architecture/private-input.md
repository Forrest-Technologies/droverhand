# Private input in a chat

The Python runtime offers `conversation_request_input` in a person's own private chat for an interactive root message. The built-in catalog name is `conversation.request_input`. Its grant always asks. New installations and catalog synchronization give eligible bots the ask grant. Removing a grant or marking it for review prevents use. The private chat host uses its fixed tool list. Scheduled, shared, delegated and board runs cannot open cards.

The [OpenAPI 1.9 contract](../../contracts/openapi/v1.json) defines five routes. The [shared example](../../contracts/openapi/private-input.json) uses synthetic identifiers. Its submission intentionally omits the token. Tests replace the confirmation and add a fresh synthetic token in memory. No fixture contains a credential.

## Request and decision

The model supplies a printable reason of 1–400 characters, plus one or both registered field names. The server defines the labels, disclosure rules, operation and destination. The agent cannot supply values, a URL, a recipient or a custom field definition.

| Field | Additional argument | Disclosure |
| --- | --- | --- |
| `answer` | None | The person must explicitly choose to share this ordinary answer with the agent. It can become conversation history. |
| `githubToken` | `repository` as one GitHub owner and repository name, separated by a slash | Only the fixed Actions read below may use the token. It never becomes an agent argument, result or message. |

The regular `tool.approval_requested` event includes the tool-call UUID and an approval binding. The caller first uses the existing `POST /api/spaces/{spaceId}/tool-calls/{callId}/decision` with only the approval decision. Approval opens a 15-minute private prompt. Denial ends the call. Neither action submits a value. The run remains waiting with `statusReason` set to `awaiting_input`. One live card per run owns its wait. The principal receives a normal `thread.changed` wakeup. Refetch on reconnect or after any ambiguous response.

## Client contract

Use TLS, normal bearer authentication or the session cookie and antiforgery header. Responses use `Cache-Control: no-store`. Resolve paths relative to `/api/spaces/{spaceId}/threads/{threadId}/private-inputs`. The `requestId` is the tool-call UUID, distinct from the framework's approval identifier. Neither that UUID nor the card's confirmation conveys authority.

| Operation | Result |
| --- | --- |
| GET collection | In-flight request UUIDs for this principal and thread, up to eight. |
| GET `/{requestId}` | Card with reason, operation, exact destination, disclosure flags, TTL choices, confirmation, status and server expiry. Only pending cards have fields. Never contains submitted values. |
| POST `/{requestId}/submit` | Send the card's confirmation, integer `ttlMinutes` of 1, 5 or 15 and the requested fields. Include `shareAnswer: true` only for an ordinary answer. Receipt contains only `status` and `expiresAt`. |
| POST `/{requestId}/decline` | No body. Ends a pending prompt as declined. |
| POST `/{requestId}/revoke` | No body. Revokes a submitted value until the adapter claims it. A conflict means the action is no longer available. |

The submission deadline starts on the server at acceptance. Submission requests immediate use. TTL is an upper bound on availability, with no guaranteed delay for revocation. A request moves from pending to submitted to consuming, then used or unavailable. It can also end as declined, revoked, expired or cancelled. Terminal receipts have a null expiry. A client should treat unknown states as closed. After a lost response, read the card and never resend a token automatically. Clear fields on dismissal, submission or expiry. Exclude them from drafts, analytics, replay capture, push messages, URLs, error reports and persistent storage.

The body limit is 8 KiB. The answer must be nonblank and at most 1,000 characters. Known secret patterns and answers containing the submitted token are refused. The token accepts 8–1,024 ASCII letters, digits, underscores or hyphens. Each API process allows 120 reads and 30 writes per user per minute, eight simultaneous prompt owners and 32 sealed entries. Invalid values return 400, inaccessible requests 401, 403 or 404, stale decisions 409, oversized bodies 413, rate limits 429 and unavailable capacity 503.

## Ownership, recovery and use

Approval records a digest of the scoped model request in the original approval event. A session advisory lock uses the existing run-claim key. The wait holds a bounded side-pool session, with no open transaction. A watcher checks the deadline and access in short tenant scopes. Run and call rows serialize decisions across API replicas. The server checks the current session, membership, private audience, owner, bot, reviewed effective grant, rules, tool definition, request and approved destination before use. The live lock must belong to the recorded database session. A copied or forked conversation cannot supply the original request.

The API process that wins submission owns and dispatches the value locally. A separate run worker receives only the filtered result. Each entry uses library AES-256-GCM with a fresh key and random 96-bit nonce. Authenticated context includes space, principal, thread, run, bot, tool call, model call, tool and definition, approval request, reason, requested fields, operation, destination and server expiry. A timer discards unused entries. Both wall-clock and monotonic deadlines apply independently of cleanup. The local broker removes the entry before decrypting. No API reads it back. Revocation or cancellation that wins before consumption prevents delivery. Once consumption commits, no component retries the request, even after a timeout.

The watcher releases its lock on cancellation, loss of access, run end or shutdown. If the lock owner dies, the next worker resolves the stranded claim as unavailable. If the submitter dies while a different process holds the wait, a 30-second abandonment deadline resolves it. A fresh request and new user decision are required. No credential, key or ciphertext enters PostgreSQL, the vault, a file or a durable queue. Run history retains safe lifecycle metadata, the explicit ordinary answer and the filtered result. The application wipes mutable buffers and discards references promptly. Python, TLS and OS buffers cannot guarantee physical erasure of every temporary copy. Operators must disable request/header tracing, body capture, disk buffering, core and heap dumps and swap for these processes and their ingress.

## First adapter

With `AllowWebTools` enabled, the server constructs exactly one authenticated HTTPS GET to `https://api.github.com/repos/{owner}/{repo}/actions/runs?per_page=1`. Use a fine-grained token restricted to Actions read access for the displayed repository. The application restricts its own operation and cannot reduce the privileges of a supplied token. The adapter opens a fresh TLS connection, follows no redirects, has an eight-second socket timeout and reads at most 256 KiB plus one overflow byte. It verifies the returned repository and maps known run states and conclusions to `pending`, `passed`, `failed` or `cancelled`. Redirects, unknown responses, oversized bodies, mismatched repositories and transport failures yield `unavailable`. No names, URLs, response text, headers or exception details reach the model.

The PostgreSQL runtime tests in `backend/tests/test_private_input_postgres.py` exercise the real tool gate, approval, private endpoints, worker recovery and resumed model input. The offline TLS tests in `backend/tests/conformance/test_private_input_conformance.py` exercise filtering, concurrent consumption, binding and deadlines with generated values.
