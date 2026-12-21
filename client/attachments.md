# Chat attachment handler

Shared upload, download, and preview for conversation files. `createApiTransport` maps `attach`, `detach`, `preview`, `saveAttachment`, and `openHtmlPreview`.

Screens never see a bearer, cookie, antiforgery token, or `authorize`. The transport resolves a picked file through injected host file operations, then calls `createAttachmentHandlers`. Do not send file bytes through `sendHttp` or `session.request`: both JSON-encode the body.

## Host wiring

```ts
import { createApiTransport } from './actions.ts'
import { createAppleFileOperations } from './appleFiles.ts'

const request = createApiTransport({
    mode: 'device',
    store,
    files: createAppleFileOperations(native.DroverFiles), // or another HostFileOperations
    // attachmentFetch defaults to createBoundedAttachmentFetch(fetch ?? globalThis.fetch)
})
```

`files.pick` opens the host picker. Return `null` when the person cancels. Return `{ problem }` when the host cannot read the file. Otherwise return a `ScopedFileHandle`. `ticket` stays with the host and is not read by the handler. `files.save` is optional; `downloadAttachment` still returns the bytes.

The browser composer accepts one file per paste or drop on its text field. A one-use ticket expires when the transfer event returns, including if the composer is busy. Plain text uses normal editing. Attach file opens the picker on all hosts. An Android live host must turn `pickAndroidFile` into a handle that can `read` the staged bytes; the sample fixture transport is unchanged and still owns sample `attach`.

The bounded fetch adapter pulls `UploadBody.next`, sets `Content-Length` when the host allows it, leaves redirects manual, and stops a download at the caller's byte limit.

## Register

`createDroverClient` builds the handlers. `createApiTransport` calls `scope()` and then:

```ts
if (chatAttachmentActions.some((name) => name === action)) {
    return client.chatAttachment(action, args, onEvent)
}
```

The lower-level client also exposes these methods.

```ts
await client.downloadAttachment(file)
const preview = await client.mintHtmlPreview(file)
await client.revokeHtmlPreview(file, grant)
client.cancelAttachment(localId) // omit localId to cancel every in-flight file call
```

The handler refuses when `args.account` or `args.space` disagree with the session. It reads the space id only from `gateway.scope()`, never from a file name or a file id.

## Android system sharing

Live Android builds advertise a share target for text, one stream or multiple streams. Sample builds disable the target. Cold launches wait for session restoration. Signed-out arrivals are discarded and the person is asked to share again. A fresh share replaces the previous review. Leaving the account, server or space cancels the work.

The host accepts external content URIs only. It stages at most 10 files, 10 MiB each and 32 MiB together, plus 32,768 text characters. A read failure rejects the batch. Paths and grants stay native. Review shows the text, filenames, sizes and current space. Choosing a bot and pressing Add to draft opens its main chat, waits for the existing draft and uses the normal attachment rules and upload handler. The composer appends the content. Sending remains a separate action.

Share file in a conversation file preview requests the authorized download without saving it. The host writes a unique cache copy in bounded chunks and launches the system chooser with read permission for that URI. The copy expires after 15 minutes while running. On startup stale copies are swept. Cancelling preparation removes the partial copy.

Run `npm run browser && node browser/androidSharing.mjs` with the local browser proof tools for the offline sample. It injects an in-memory sharing port into the test page only. Android intent delivery, provider grants and recipient behavior require a live-transport build on a device.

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

## Session authorize

`AttachmentGateway` requires `authorize(scope, method)` with the same bearer, cookie, and antiforgery rules as `request` and `openStream`. A native bearer sends `Authorization` and neither the cookie nor `X-XSRF-TOKEN`. A browser POST or DELETE sends `X-XSRF-TOKEN` and `credentials: 'include'`.

The shared session authorizes file operations for the captured origin, user, space and generation. The host supplies storage and file operations only.

## Actions

`attach` args are `{ account, space, thread, count, ticket? }`. `count` is how many files the draft already holds. Tests may pass `handle`; screens do not.

- The person cancels the picker: the transport returns `null` and does not call `handle`.
- The handler releases `handle` when it finishes, fails, or refuses.
- Progress events are `{ kind: 'upload', sent, total }`, the shape `Chat.tsx` already reads.
- A limit or a 413, 422, or 503 refusal returns `{ problem, refusal? }` and no file id.
- Success returns `{ id, name, size, contentType, kind, width?, height?, caption? }`.

`detach` args are `{ account, space, file }` and DELETE `/api/spaces/{spaceId}/files/{fileId}`.

`preview` args are `{ account, space, file, kind }`. `kind` is ignored; the server decides. Chat and project members use the same file-id endpoint. A non-null refusal suppresses the preview. The viewer displays bounded text, images or up to ten PDF pages of extracted text or PNG scans.

`saveAttachment` passes the bounded original to `files.save` and returns only a file id. Cancel or close stops an outstanding download before handoff. Project downloads still use `downloadProjectFile`.

`openHtmlPreview` is browser-only. The viewer requires a credentialless sandboxed iframe and loads the validated single-use address with no referrer. Closing the viewer revokes the grant in its original scope even if the grant arrived after close. See [ADR 0017](../docs/adr/0017-preview-untrusted-files-by-type.md).

`downloadAttachment` is GET `?download=true`. The host saves `bytes`. It must not navigate the app origin to the file URL. Inline `text/html` is refused.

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

## Apple files

The Apple development host compiles `client/apple/Files/DroverFiles.mm` and passes `createAppleFileOperations(NativeModules.DroverFiles)` as `files`. It also passes `appleAttachmentFetch` so upload and download bytes stay binary. `appleFetch` remains the JSON and SSE port and still accepts only string bodies.

## Gaps

- Android live entry passes `createAndroidFileOperations` and `createAndroidAttachmentFetch`. Sample fixture `attach` is unchanged.
- Apple uploads use `appleAttachmentFetch`, which sends exact bytes through `DroverHttp` and does not cast `appleFetch` to a binary platform fetch.
- Native hosts use the picker for attachments and show a save fallback for HTML. The host save implementations stage files locally. Device export and share sheets require separate platform verification.
