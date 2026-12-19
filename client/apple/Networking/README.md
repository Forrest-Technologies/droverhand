# Apple streaming HTTP

This directory owns the Apple URLSession adapter for [#1851](https://github.com/Forrest-Technologies/droverhand/issues/1851). It does not build the React Native host. [#1850](https://github.com/Forrest-Technologies/droverhand/issues/1850) compiles the host and links these sources. Production registration stays unchanged until #1844.

`DroverHttpModule.mm` self-registers as `DroverHttp`. The host only needs to compile `DroverHttp.mm` and `DroverHttpModule.mm` into the iOS and Mac Catalyst targets, with this directory on the header search path, and link Foundation. If the objects land in a static library, pass `-ObjC` so `+load` is kept.

The shared fetch port is the named export `appleFetch` in `client/src/appleFetch.ts`. It matches `ClientOptions.fetch`. Attachment upload and download use `appleAttachmentFetch` in `client/src/appleAttachmentFetch.ts`, which sends file bytes as `bodyBase64` so a UTF-8 string cannot rewrite them. Both read `DroverHttp` from `globalThis.nativeModuleProxy` or `__turboModuleProxy`. If the host's `NativeModules.DroverHttp` is the live object, bind it once before the first request:

```ts
import { NativeModules } from 'react-native'
import { appleFetch, bindAppleHttp } from './src/appleFetch'

bindAppleHttp(NativeModules.DroverHttp)
// ClientOptions.fetch = appleFetch
```

The adapter streams the body, cancels a blocked read, refuses redirects, and does not keep a cookie jar. JSON bodies stay UTF-8 strings. Binary bodies arrive as Base64, decode to the exact bytes, and stop at `DroverHttpMaxBodyBytes`. Each `Set-Cookie` header is returned on its own, including values whose `Expires` date contains a comma. Cookie and authorization values are not written into errors.

`DroverSocketModule.mm` self-registers as `DroverSocket` for the live-call WebSocket. It uses `URLSessionWebSocketTask`, refuses redirects, sends no `Origin`, keeps no cookie jar, and bounds each frame at 1 MB. `createAppleCallConnect` in `client/src/appleCallSocket.ts` adds the device bearer at connect time.

## Verify

From `client/`:

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run typecheck
node --test tests/appleFetch.test.mjs tests/appleAttachmentFetch.test.mjs
apple/Networking/check.sh
node --test tests/apple-call.test.mjs
```

`check.sh` runs a local controlled HTTP server and a local call WebSocket against the native clients, then compiles both modules for iOS, the iOS simulator, and Mac Catalyst. It uses the React Native headers from `client/node_modules/react-native`. It does not launch a simulator or a device.
