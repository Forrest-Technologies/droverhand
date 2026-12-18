# Chat attachment handler

Shared upload, download, and preview for conversation files. This is the handoff for the transport owner (#1839). It is not registered in `createApiTransport`.

Screens keep calling `attach`, `detach`, and `preview`. The registry resolves a picked file to a `ScopedFileHandle`, then calls `createAttachmentHandlers`. Do not send file bytes through `sendHttp` or `session.request`: both JSON-encode the body.

## Register

```ts
import { createAttachmentHandlers } from './attachmentHandlers.ts'

const attachments = createAttachmentHandlers(gateway)
// createAttachmentHandlers already subscribes to gateway.onReset.

// Inside dispatch, after the existing scope() call:
if (attachments.knows(action)) return attachments.handle(action, args, onEvent)
```

`knows` is only `attach`, `detach`, and `preview`. Download and HTML preview are methods, because the pilot inventory has no action for them:

```ts
await attachments.download({ account, space, file })
const preview = await attachments.mintHtmlPreview({ account, space, file })
await attachments.revokeHtmlPreview({ account, space, file, grant })
attachments.cancel(localId) // one upload; omit localId to cancel every in-flight file call
```

Call the existing `scope()` helper before `handle`, so `args.account` and `args.space` already match the session. The handler refuses when they disagree. It reads the space id only from `gateway.scope()`, never from a file name or a file id.

## Gateway

```ts
const gateway = {
    scope() {
        if (!session.origin || !session.person || !session.spaceId) return null
        return {
            origin: session.origin,
            userId: session.person.userId,
            email: session.person.email,
            spaceId: session.spaceId,
            generation: session.generation,
        }
    },
    onReset: (listener) => session.onReset(listener),
    async authorize(scope, method) {
        // Mint the bearer, cookie, and antiforgery token for scope.origin.
        // Return null when that origin's credentials are gone.
        // Never substitute the credentials of a newer origin.
    },
    fetch(url, init) {
        // init.redirect is 'manual'. Do not follow a redirect.
        // When init.body has next(), set Content-Length to init.body.length and pull
        // next(init.signal) until it returns null, writing each chunk as it is pulled.
        // A browser forbids setting Content-Length from page script; the adapter sets it.
    },
    timeoutMs: 100_000,
}
```

`session` does not expose `authorize` today. Add it beside `request` and `openStream`, using the same bearer, cookie, and antiforgery rules. A native bearer sends `Authorization` and neither the cookie nor `X-XSRF-TOKEN`. A browser POST or DELETE sends `X-XSRF-TOKEN` and `credentials: 'include'`.

## Actions

`attach` args are `{ account, space, thread, count, handle }`. `count` is how many files the draft already holds. `ticket` stays with the host picker and is not read.

- The person cancels the picker: return `null` from the registry and do not call `handle`.
- The handler releases `handle` when it finishes, fails, or refuses.
- Progress events are `{ kind: 'upload', sent, total }`, the shape `Chat.tsx` already reads.
- A limit or a 413, 422, or 503 refusal returns `{ problem, refusal? }` and no file id.
- Success returns `{ id, name, size, contentType, kind, width?, height?, caption? }`.

`detach` args are `{ account, space, file }` and DELETE `/api/spaces/{spaceId}/files/{fileId}`.

`preview` args are `{ account, space, file, kind }`. `kind` is ignored; the server decides. A `project` value is rejected so project files stay on the pilot gateway. The result is the existing screen shape: an image data URI, `{ text, cut }`, or `null`.

`download` is GET `?download=true`. The host saves `bytes`. It must not navigate the app origin to the file URL. Inline `text/html` is refused.

`mintHtmlPreview` returns `{ address, grant }` only for an `https` address on another site, whose only query is the same 64-character grant. Anything else returns `{ problem }` and revokes the grant. Open a returned address with no session cookies and no app-origin frame. Call `revokeHtmlPreview` if the surface closes before the grant is used.

## Routes

| Call | Method and path |
| --- | --- |
| Rules | `GET /api/spaces/{spaceId}/threads/{threadId}/attachment-rules` |
| Upload | `POST /api/spaces/{spaceId}/threads/{threadId}/files?name=` |
| Remove | `DELETE /api/spaces/{spaceId}/files/{fileId}` |
| Preview | `GET /api/spaces/{spaceId}/files/{fileId}/native-preview` |
| Download | `GET /api/spaces/{spaceId}/files/{fileId}?download=true` |
| Download cap | `GET /api/spaces/{spaceId}/files/rules` |
| HTML preview | `POST /api/spaces/{spaceId}/files/{fileId}/preview` |
| Revoke | `POST /api/spaces/{spaceId}/files/{fileId}/preview/revoke` |

Upload uses `Content-Type: application/octet-stream`. A declared size is the `Content-Length`. A size of zero is measured first, up to `maxFileBytes`, and is not posted when it is larger.

## Handle

```ts
const handle: ScopedFileHandle = {
    localId, // host id, used by cancel(localId)
    name,
    size, // byte length, or 0 when the picker cannot say
    contentType, // optional; the server still inspects the bytes
    width, // optional pixel size for the 32-million-pixel bound
    height,
    read(signal) { /* yield Uint8Array chunks; stop when signal aborts */ },
    release() { /* drop the local bytes */ },
}
```

Pass chunks of about 64 KiB (`attachmentReadBytes`) when the host can. The handler also splits larger chunks.

A handle is bound to the origin, account, space, and generation that accepted it. A sign-out, `bind`, or `useSpace` bumps `generation` and aborts the upload. If the server had already stored the file, the handler deletes that file on the original space and origin. When `authorize` can no longer speak for that origin, the delete is skipped and the server's unsent sweep removes the file later.
