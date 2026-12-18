# Chat attachment handler

Shared upload, download, and preview for conversation files. `createApiTransport` now maps `attach`, `detach`, and `preview`. Download and HTML preview stay methods on `createDroverClient`, because the pilot inventory has no action for them.

Screens keep calling `attach`, `detach`, and `preview`. They never see a bearer, cookie, antiforgery token, or `authorize`. The transport resolves a picked file through injected host file operations, then calls `createAttachmentHandlers`. Do not send file bytes through `sendHttp` or `session.request`: both JSON-encode the body.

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

A browser host can wrap `File` the same way. An Android live host must turn `pickAndroidFile` into a handle that can `read` the staged bytes; the sample fixture transport is unchanged and still owns sample `attach`.

The bounded fetch adapter pulls `UploadBody.next`, sets `Content-Length` when the host allows it, leaves redirects manual, and stops a download at the caller's byte limit.

## Register

`createDroverClient` builds the handlers. `createApiTransport` calls `scope()` and then:

```ts
if (chatAttachmentActions.some((name) => name === action)) {
    return client.chatAttachment(action, args, onEvent)
}
```

Download, HTML preview, and cancel are client methods, not screen actions:

```ts
await client.downloadAttachment(file)
const preview = await client.mintHtmlPreview(file)
await client.revokeHtmlPreview(file, grant)
client.cancelAttachment(localId) // omit localId to cancel every in-flight file call
```

The handler refuses when `args.account` or `args.space` disagree with the session. It reads the space id only from `gateway.scope()`, never from a file name or a file id.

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

#1839 adds `session.authorize(scope, method)` exactly in that shape. This change does not edit `session.ts`. The gateway uses `session.authorize` when it is present. Until then a host may pass `authorize` on `createApiTransport` / `createDroverClient`. If neither exists, every file call fails closed with `Sign in before continuing.` Screens never receive `authorize`.

## Actions

`attach` args are `{ account, space, thread, count, ticket? }`. `count` is how many files the draft already holds. Tests may pass `handle`; screens do not.

- The person cancels the picker: the transport returns `null` and does not call `handle`.
- The handler releases `handle` when it finishes, fails, or refuses.
- Progress events are `{ kind: 'upload', sent, total }`, the shape `Chat.tsx` already reads.
- A limit or a 413, 422, or 503 refusal returns `{ problem, refusal? }` and no file id.
- Success returns `{ id, name, size, contentType, kind, width?, height?, caption? }`.

`detach` args are `{ account, space, file }` and DELETE `/api/spaces/{spaceId}/files/{fileId}`.

`preview` args are `{ account, space, file, kind }`. `kind` is ignored; the server decides. A `project` value is rejected so project files stay on the pilot gateway. The result is the existing screen shape: an image data URI, `{ text, cut }`, or `null`.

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

`client/apple/Files/DroverFiles.mm` is the document picker, staged read, release, and save module `DroverFiles`. `client/src/appleFiles.ts` turns that module into `HostFileOperations`. The Apple project owner adds the `.mm` file to the host target and passes `createAppleFileOperations(NativeModules.DroverFiles)` as `files`. This change does not edit the Apple project, networking, media, or entry point.

## Gaps

- `session.authorize` is not on this branch. File calls fail closed until #1839 lands, unless a host injects `authorize`.
- Android live entry does not yet pass `files` or a binary upload body. Sample fixture `attach` is unchanged.
- Apple project registration of `DroverFiles` is owned by the Apple host.
- Browser drop and paste still need a host `files.pick` (or a drop path that returns a handle).
- `choosePortrait`, project files, and `picture` stay on the pilot gateway.
