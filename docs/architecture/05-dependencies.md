# 5. Dependencies

DroverHand is Apache-2.0. Allowed licenses for shipping code are listed in `licenses/allowed.json`:
`Apache-2.0`, `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `PostgreSQL`, and `MS-PL`.
Never ship MPL, GPL, LGPL, or AGPL in serving images.

## Permissive licenses

Permissive licenses in `licenses/allowed.json` are allowed without separate maintainer approval for a package and any component bundled inside it. Notices ship with the distribution.

## Licenses that need approval

Any license outside `licenses/allowed.json` (copyleft such as LGPL/GPL/AGPL/MPL, separate patent terms, CC-BY material that ships, source-available, non-commercial, or missing terms) requires approval from a maintainer other than the author, recorded here or in `docs/architecture/android-license-decisions.md`.

**Pending approval.** The pinned iOS and Mac Catalyst previews carry four open reviews: the SocketRocket patent grant, three texts embedded in Hermes, the LLVM exception, and the Lucent documentation notice. Brian reported on 2026-12-19 that both maintainers agreed to internal iOS TestFlight and the pinned notarized Mac Catalyst DMG on a public GitHub prerelease. Linked approvals are pending. A complete record in `client/apple/notices/preview-approvals.json`, with both maintainers' linked approvals, counts as recorded here for that exact scope only. See [Apple preview reviews](mobile-preview-license-decisions.md#apple-preview-reviews).

## Bundled component review

A bundled third-party component under different permissive terms requires review and explicit notice verification before adoption (see `client/audit/run.sh` for reviewed npm inputs).

## Development-only tools

Tools that never enter a serving image or shipping client bundle (such as `ruff`, `mypy`, `pytest`, `certifi`, and `pathspec` in Python dev environments, or `typescript` and `metro` in `client/devDependencies`) are separated from runtime exports. `backend/checks/licenses.py` refuses dev-only MPL packages in runtime CycloneDX SBOMs.

## Python backend dependencies (`backend/uv.lock`)

Locked with `uv` for CPython 3.13. `backend/checks/licenses.py` checks every locked runtime wheel and compiled component against `licenses/allowed.json` on every pull request.

| Dependency | License | Use |
| --- | --- | --- |
| `fastapi`, `starlette`, `uvicorn`, `websockets` | MIT / BSD-3-Clause | HTTP, SSE, and WebSocket server |
| `pydantic`, `pydantic-core` | MIT | Wire models and request validation |
| `asyncpg` | Apache-2.0 | PostgreSQL driver (`TenantScope` + parameterized SQL) |
| `agent-framework-core` | MIT | Microsoft Agent Framework for Python (confined to `drover/agents`) |
| `aiohttp`, `httpx`, `httpcore`, `h11`, `yarl`, `multidict` | Apache-2.0 / BSD-3-Clause / MIT | Guarded outbound HTTP and provider adapters |
| `cryptography`, `pyopenssl`, `cffi` | Apache-2.0 / BSD-3-Clause / MIT | Vault encryption, Web Push (RFC 8291/8292), DTLS/SRTP |
| `aioice`, `pylibsrtp` (`media` extra, API image only) | BSD-3-Clause | Server-side WebRTC media transport for live avatars |
| `OpenH264` 2.6.0 (built from pinned commit via `backend/build-openh264.sh`, API image only) | BSD-2-Clause | Server-side H.264 decoding for live avatar video |
| `pillow` | MIT-CMU | Bounded image previews and avatar JPEG encoding |
| `pypdf` | BSD-3-Clause | Bounded PDF text extraction |
| `regex`, `pyyaml`, `python-dotenv`, `msgspec`, `dnspython`, `opentelemetry-api` | Apache-2.0 / MIT / BSD / ISC | Text segmentation, config, DNS guard, telemetry |

## Client dependencies (`client/package-lock.json`)

Shared React and React Native client dependencies under [ADR 0053](../adr/0053-shared-react-client.md) and [ADR 0058](../adr/0058-droverhand-is-react-clients-and-a-python-server.md).

| Dependency | License | Use |
| --- | --- | --- |
| `react` 19.3.0 | MIT | Shared UI runtime |
| `react-native` 0.88.2 | MIT | Shared React Native runtime for iOS and Android hosts |
| `react-dom` 19.3.0, `react-native-web` 0.21.2 (`client/browser/scratch/package-lock.json`) | MIT | Static browser bundle built by `npm run browser` (`client/browser/build.mjs` verifies every scratch package against `licenses/allowed.json`) |
| `typescript`, `metro`, `@react-native/metro-config`, `@react-native/babel-preset` | Apache-2.0 / MIT | Development-only typechecking and bundling |

For Android native release classpath license decisions, see [android-license-decisions.md](android-license-decisions.md).

## Android host dependencies (`client/android/gradle/libs.versions.toml`)

Resolved Maven artifacts are checked by `./gradlew :app:verifyAndroidDependencyLicenses`. The React Native, Hermes, and OkHttp rows are in [android-license-decisions.md](android-license-decisions.md).

| Dependency | License | Use |
| --- | --- | --- |
| `com.google.firebase:firebase-messaging` 26.0.3 | Apache-2.0 | FCM token and wake messages for opt-in Expo push (#1856, [ADR 0054](../adr/0054-expo-push-is-an-opt-in-channel-for-independent-servers.md)). Pinned exactly. `FirebaseApp` is built from build-time options; no Google Services plugin and no `google-services.json`. |

**Pending approval.** `firebase-messaging` itself is Apache-2.0, but five `com.google.android.gms:play-services-*` artifacts and `com.google.firebase:firebase-iid-interop` and `firebase-measurement-connector` in its dependency closure declare the Android Software Development Kit License, which is not in `licenses/allowed.json`. This change does not approve them and does not edit the allowlist. `verifyAndroidDependencyLicenses` reports them as pending (and fails under `-Pdrover.strictLicenses=true`), `client/android/notices/pending-reviews.json` lists them so distribution preflight stays closed, and approval from a maintainer other than the author is still to be recorded here. Details: [android-license-decisions.md](android-license-decisions.md#firebase-cloud-messaging-1856).
