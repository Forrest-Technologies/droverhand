# 5. Dependencies

DroverHand is Apache-2.0. Allowed licenses for shipping code are listed in `licenses/allowed.json`:
`Apache-2.0`, `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `PostgreSQL`, and `MS-PL`.
Never ship MPL, GPL, LGPL, or AGPL in serving images.

## Permissive licenses

Permissive licenses in `licenses/allowed.json` are allowed without separate maintainer approval for a package and any component bundled inside it. Notices ship with the distribution.

## Licenses that need approval

Any license outside `licenses/allowed.json` (copyleft such as LGPL/GPL/AGPL/MPL, separate patent terms, CC-BY material that ships, source-available, non-commercial, or missing terms) requires approval from a maintainer other than the author, recorded here or in `docs/architecture/android-license-decisions.md`.

### Apple previews

Approval and merge of this policy by a maintainer other than the author records the following limited exception for `ai.droverhand.client`. It covers internal iOS TestFlight and a notarized Mac Catalyst DMG on a **public GitHub prerelease**. External TestFlight groups, App Store releases, general availability, standalone SDK distribution and Android are outside this decision.

For React Native 0.88.2 and stock Hermes 260318099.0.5, accept SocketRocket 0.7.1 with its separate Facebook patent grant, the embedded LLVH ConvertUTF, regex and MD5 terms, and Apache-2.0 WITH LLVM-exception for LLVH and Dragonbox. Include the SocketRocket copyright, header and patent texts. Include the Lucent notices in each package and the accompanying [Apple README](../../client/apple/README.md#native-component-notices). The stock iOS runtime includes Boost.Context under BSL-1.0. Retain its notice.

[Preview pins](../../client/apple/notices/preview-approvals.json) bind this decision to each channel, its audited slices, the upstream archives, component inventory and notices. Changes require review in the same PR as the updated pins. Eligible previews sign automatically from the protected `develop` branch after unsigned builds pass. See [decision C](mobile-preview-license-decisions.md#apple-preview-reviews) for the risk and review reminder.

### Android Play internal

On 2026-12-20, Steven Forrest and Brian Lehmann agreed to remove the additional workflow approval gate for the push-enabled `ai.droverhand.client` bundle built from `develop` for Google Play Internal testing. [Maintainer discussion](https://forresttechnologiesco.slack.com/archives/D0BEQJG475L/p1797802165320329)

The internal release decision covers the six entries in the [Android review record](../../client/android/notices/pending-reviews.json):

- Accept the separate Facebook patent grant that accompanies Bolts Tasks 1.4.0 for this channel. The release ships its copyright and patent texts.
- Accept the exact MPL-2.0 Public Suffix List data used by OkHttp 4.9.2. The packaged notices include the MPL text and the verified link to the matching editable source.
- Accept the embedded LLVH ConvertUTF, regular-expression and MD5 terms in Hermes 260318099.0.5.
- Accept Apache-2.0 WITH LLVM-exception for LLVH and Dragonbox in that Hermes build and libc++ from Android NDK 27.1.12297006.
- Accept the Android Software Development Kit License for the exact Google Play services and Firebase interop dependencies identified in the audited release inventory. The packaged notices identify the upstream terms.
- Distribute the Lucent notices and IJG acknowledgment in the package and in the accompanying [Android README](../../client/android/README.md#native-component-notices).

This decision supersedes the proposed Android Bolts exception process for this scope. The Play Internal testing workflow verifies the signed bundle, release inventory, native libraries, notices and SBOM before requesting a Play token. Dependency changes follow the standard review process above. Steven Forrest also approved public GitHub prereleases of the Google Play-signed universal APK generated from that same verified `develop` bundle. The six decisions above apply to this APK. The release includes a checksum and links to the native notices at the source commit. Anyone can download the APK without joining the Play test. By the owner's decision, the same prerelease also publishes the release APK that the workflow built from that verified source and signed with the upload key, and the signed companion APK, each with a checksum. The six decisions above apply to the upload-key-signed APK as well: the preflight verifies that it carries the same app modules and notices as the bundle. No key material, keystore or push configuration is published. [ADR 0076](../adr/0076-the-direct-android-apk-is-signed-with-the-play-upload-key.md) records the signing choice and its consequences. Production, open testing, closed testing and other distribution channels require their own decisions.

## Bundled component review

A bundled third-party component under different permissive terms requires review and explicit notice verification before adoption (see `client/audit/run.sh` for reviewed npm inputs).

### Windows preview

Approval and merge of this section by a maintainer other than the author records the following decisions for the DroverHand Windows app and its public GitHub preview release, for x64 and ARM64. Steven Forrest accepted the terms in the first item on 2026-12-23.

- Accept the Microsoft Software License Terms of the Windows App SDK 1.8, the Visual Studio redistributable terms of the Visual C++ runtime, and the Inno Setup License of Inno Setup 6. The Microsoft components ship unmodified.
- Accept the Boost headers (BSL-1.0) compiled into the app. The app's notices include the license text.
- Accept `caniuse-lite` 1.0.30001835 (CC-BY-4.0) and `unicode-match-property-value-ecmascript` 2.2.1 (MIT with generated Unicode data) in `client/windows/package-lock.json`. Both are the artifacts already reviewed for the main client, and both are used only to build. `client/audit/pins.json` pins the complete lockfile, so any change to it needs review.

### Linux preview

Approval and merge of this section by a maintainer other than the author records the following decisions for the DroverHand Linux app and its public GitHub preview release, for x64 and ARM64. Steven Forrest accepted the terms on 2026-12-24.

- Accept the embedded LLVH ConvertUTF, regular-expression and MD5 terms in Hermes 260318099.0.5, and Apache-2.0 WITH LLVM-exception for LLVH and Dragonbox in that build. They are the terms accepted for the [Android Play internal](#android-play-internal) app. The app's notices include the texts.
- Distribute the Lucent notices in the packages and in the accompanying [Linux README](../../client/linux/README.md#native-component-notices).
- Accept `caniuse-lite` 1.0.30001835 (CC-BY-4.0) and `unicode-match-property-value-ecmascript` 2.2.1 (MIT with generated Unicode data) in `client/linux/package-lock.json`. Both are the artifacts already reviewed for the main client, and both are used only to build. `client/audit/pins.json` pins the complete lockfile, so any change to it needs review.

## Development-only tools

Tools that never enter a serving image or shipping client bundle (such as `ruff`, `mypy`, `pytest`, `pytest-xdist` and its `execnet` (both MIT), `certifi`, and `pathspec` in Python dev environments, or `typescript` and `metro` in `client/devDependencies`) are separated from runtime exports. `backend/checks/licenses.py` refuses dev-only MPL packages in runtime CycloneDX SBOMs.

## Python backend dependencies (`backend/uv.lock`)

Locked with `uv` for CPython 3.13. `backend/checks/licenses.py` checks every locked runtime wheel and compiled component against `licenses/allowed.json` on every pull request.

| Dependency | License | Use |
| --- | --- | --- |
| `fastapi`, `starlette`, `uvicorn`, `websockets` | MIT / BSD-3-Clause | HTTP, SSE, and WebSocket server |
| `uvloop` (libuv 1.53.0 linked in) | MIT OR Apache-2.0; libuv is MIT AND BSD-2-Clause AND ISC (`LICENSE` and `LICENSE-extra` in the uvloop source archive `uv.lock` pins) | The event loop uvicorn serves with; not installed on Windows |
| `pydantic`, `pydantic-core` | MIT | Wire models and request validation |
| `asyncpg` | Apache-2.0 | PostgreSQL driver (`TenantScope` + parameterized SQL) |
| `pgvector` 0.8.2 (in the PostgreSQL image `compose.yaml` pins; not a Python package) | PostgreSQL | The distance between two vectors, for [search by meaning](02-data-model.md#search-by-meaning). Optional: the server also runs on a database without it. The query is written by hand and the vectors go in and out as `real[]`, so no client package is needed |
| `agent-framework-core` | MIT | Microsoft Agent Framework for Python (confined to `drover/agents`) |
| `aiohttp`, `httpx`, `httpcore`, `h11`, `yarl`, `multidict` | Apache-2.0 / BSD-3-Clause / MIT | Guarded outbound HTTP and provider adapters |
| `aws-sdk-signers` | Apache-2.0 | Sign S3 requests with explicit credentials. Azure Blob uses standard-library Shared Key HMAC and WebDAV uses Basic authentication over HTTPS. All three use the guarded HTTP connector. |
| `cryptography`, `pyopenssl`, `cffi` | Apache-2.0 / BSD-3-Clause / MIT | Vault encryption, Web Push (RFC 8291/8292), DTLS/SRTP |
| `aioice`, `pylibsrtp` (`media` extra, API image only) | BSD-3-Clause | Server-side WebRTC media transport for live avatars |
| `OpenH264` 2.6.0 (built from pinned commit via `backend/build-openh264.sh`, API image only) | BSD-2-Clause | Server-side H.264 decoding for live avatar video |
| `pillow` | MIT-CMU | Bounded image previews and avatar JPEG encoding |
| `pypdf` | BSD-3-Clause | Bounded PDF text extraction |
| `regex`, `pyyaml`, `python-dotenv`, `msgspec`, `dnspython`, `opentelemetry-api` | Apache-2.0 / MIT / BSD / ISC | Text segmentation, config, DNS guard, telemetry |

`drover/providers` turns a model connection into a chat client (`ProviderClientFactory`), a picture generator (`images.py`) or an embedder (`embeddings.py`). Each has its own conformance suite, and no vendor package is needed for any of them: the compatible wire is spoken over `aiohttp`.

## Memory service dependencies (`backend/mem0/uv.lock`)

The memory service ([ADR 0072](../adr/0072-mem0-is-the-memory-service-that-ships.md)) is an image of its own with a lock of its own. `backend/checks/licenses.py` checks it in the same way. Nothing in it needs an approval.

| Dependency | License | Use |
| --- | --- | --- |
| `mem0ai` 2.2.1 | Apache-2.0 | Takes facts out of conversations and ranks them for a question |
| `pytz` | MIT | Mem0 uses it for dates |
| `asyncpg`, `pydantic`, `starlette`, `uvicorn` and what they need | As above | The same versions as `backend/uv.lock` |

Mem0 declares six more packages, which are not installed. `override-dependencies` in `backend/mem0/pyproject.toml` leaves out `httpx`, `openai`, `posthog`, `protobuf`, `qdrant-client` and `sqlalchemy`, and with them `requests`, `certifi` (MPL-2.0), `tqdm` (MPL-2.0 AND MIT) and `numpy`. `psycopg` (LGPL-3.0) is an extra of Mem0 that is not asked for. Without `posthog` there is no telemetry to turn off.

## Client dependencies (`client/package-lock.json`)

Shared React and React Native client dependencies under [ADR 0053](../adr/0053-shared-react-client.md) and [ADR 0058](../adr/0058-droverhand-is-react-clients-and-a-python-server.md).

| Dependency | License | Use |
| --- | --- | --- |
| `marked` 18.4.4 | MIT, includes the BSD-3-Clause Markdown notice | Tokenize bot replies for shared native text rendering |
| `react` 19.3.0 | MIT | Shared UI runtime |
| `react-native` 0.88.2 | MIT | Shared React Native runtime for iOS and Android hosts |
| `react-dom` 19.3.0, `react-native-web` 0.21.2 (`client/browser/scratch/package-lock.json`) | MIT | Static browser bundle built by `npm run browser` (`client/browser/build.mjs` verifies every scratch package against `licenses/allowed.json`) |
| `typescript`, `metro`, `@react-native/metro-config`, `@react-native/babel-preset` | Apache-2.0 / MIT | Development-only typechecking and bundling |

For Android native release classpath license decisions, see [android-license-decisions.md](android-license-decisions.md).

## Mac desktop helper (`client/desktop`)

The Mac app carries a helper for desktop control under [ADR 0064](../adr/0064-the-mac-app-controls-the-computer-itself.md). `client/desktop/python.json` pins its Python, and `client/desktop/components.json` lists what that Python contains. `client/desktop/desktop_notices.py` checks every term against `licenses/allowed.json` and writes the notices. The Mac preview pin covers both files and the license texts. No part needs an exception.

| Dependency | License | Use |
| --- | --- | --- |
| CPython 3.13.18 from `python-build-standalone` 20261215, with OpenSSL, bzip2, Expat, libffi, liblzma, libuuid and mpdecimal | Python-2.0, CNRI-Python, Apache-2.0, bzip2-1.0.6, MIT, 0BSD, BSD-3-Clause, BSD-2-Clause | Runs the connector and screen host. Shipped without its test, Tk, terminal and database parts |
| `aiohttp` and its dependencies, `pillow` | Apache-2.0, MIT, PSF-2.0, BSD-3-Clause, MIT-CMU | Desktop control, at the versions in `backend/uv.lock` |

## Windows app (`client/windows`)

The Windows app has its own lockfile under [ADR 0063](../adr/0063-windows-gets-a-native-app-with-desktop-control.md). `client/windows/bundle.cjs` checks every package that enters the bundle against `licenses/allowed.json`, and `client/windows/tools/notices.py` writes the notices of everything the app ships.

| Dependency | License | Use |
| --- | --- | --- |
| `react` 19.2.3, `react-native` 0.85.3 | MIT | The versions that React Native for Windows 0.85 accepts |
| `react-native-windows` 0.85.4 | MIT | Native renderer and module host. Its source is compiled into the app with fmt (MIT), Folly (Apache-2.0), fast_float (MIT) and Boost headers (BSL-1.0) |
| Hermes for Windows | MIT | JavaScript engine |
| Windows App SDK 1.8 | Microsoft Software License Terms | Window, composition and input runtime, shipped unmodified beside the app. Outside `licenses/allowed.json`. See [Windows preview](#windows-preview). |
| Microsoft Visual C++ runtime | Visual Studio redistributable terms | C++ runtime, shipped unmodified beside the app. See [Windows preview](#windows-preview). |
| CPython 3.13, `aiohttp` and its dependencies, `pillow` | PSF-2.0, Apache-2.0, MIT, BSD-3-Clause, MIT-CMU | Desktop control, at the versions in `backend/uv.lock` |
| `metro` 0.84.6, `typescript` 5.9.3 and their packages | MIT, Apache-2.0, BSD, ISC, BlueOak-1.0.0, and for `caniuse-lite` CC-BY-4.0 | Development-only. `overrides` in `client/windows/package.json` holds `minimatch` and `fast-xml-parser` at patched versions, because the React Native command line tools ask for older ones. Remove them when those tools move on. `caniuse-lite` and `unicode-match-property-value-ecmascript` are the versions reviewed for the main client. See [Windows preview](#windows-preview). |
| Inno Setup 6 | Inno Setup License | Builds the installer. Its setup program is part of the installer. See [Windows preview](#windows-preview). |

## Linux app (`client/linux`)

The Linux app has its own lockfile under [ADR 0065](../adr/0065-linux-gets-a-native-app-with-desktop-control.md). `client/linux/bundle.cjs` checks every package that enters the bundle against `licenses/allowed.json`. `client/linux/sources.json` pins the commit of every C++ source, and `client/linux/notices/components.json` lists the native components with their terms. `client/linux/tools/notices.py` writes the notices of everything the app ships and stops at terms that nobody accepted.

| Dependency | License | Use |
| --- | --- | --- |
| `react` 19.3.0, `react-native` 0.88.2 | MIT | The versions of the other apps. The C++ core is compiled into the app with Folly (Apache-2.0), fast_float (MIT), JSON for Modern C++ (MIT), and headers of fmt (MIT), Boost (BSL-1.0), double-conversion and glog (BSD-3-Clause) |
| `basalt-core`, `basalt-gtk` 0.2.17 | MIT | The Linux host of React Native. It contains Monocypher (BSD-2-Clause). `client/linux/patches/basalt-gtk.patch` corrects a crash, a field that lost its text and texts that ended at a line break; remove each part when a release has that fix |
| Hermes 260318099.0.5 | MIT, with parts under other terms | JavaScript engine, compiled from source. See [Linux preview](#linux-preview). |
| CPython 3.13.18 from `python-build-standalone` 20261215, `aiohttp` and its dependencies, `pillow` | As for the [Mac desktop helper](#mac-desktop-helper-clientdesktop), and zlib | Desktop control, at the versions in `backend/uv.lock` |
| GTK 4, GLib, Pango, libsoup 3, libsecret, ICU and other system libraries | LGPL-2.1-or-later, Unicode-3.0 for ICU, and others | Linked dynamically from the person's system. The packages do not contain them |
| `metro` 0.87.4, `typescript` 5.9.3, `yarn` 1.22.22 and their packages | MIT, Apache-2.0, BSD, ISC, BlueOak-1.0.0, 0BSD, and for `caniuse-lite` CC-BY-4.0 | Development-only. Basalt's setup script wants `yarn` and would otherwise fetch it. See [Linux preview](#linux-preview). |

## Android companion (`companion/android`)

The Kotlin companion ships kotlinx coroutines and serialization, AndroidX, Material 3, and the Shizuku API (MIT). Its connector uses `java.net.HttpURLConnection`; OkHttp is test-only through MockWebServer and is not in the release runtime classpath. `:app:verifyLicenses` reads debug and release Maven POM licenses, and `:app:verifyReleaseApk` refuses an APK containing `okhttp3/internal/publicsuffix/`, so the MPL-2.0 Public Suffix List described in [android-license-decisions.md](android-license-decisions.md#what-ships) does not ship in the companion.

| Dependency | License | Maintainer and use |
| --- | --- | --- |
| Java-WebSocket 1.6.0 | MIT | TooTallNate and contributors. The Companion wraps the client for authenticated, bounded SIM call audio over WSS. |
| SLF4J API 2.0.13 | MIT | QOS.ch. Transitive logging API for Java-WebSocket. No logging provider is bundled. |

## Android host dependencies (`client/android/gradle/libs.versions.toml`)

Resolved Maven artifacts are checked by `./gradlew :app:verifyAndroidDependencyLicenses`. The React Native, Hermes, and OkHttp rows are in [android-license-decisions.md](android-license-decisions.md).

| Dependency | License | Use |
| --- | --- | --- |
| `com.google.firebase:firebase-messaging` 26.0.3 | Apache-2.0 | FCM token and wake messages for opt-in Expo push (#1856, [ADR 0054](../adr/0054-expo-push-is-an-opt-in-channel-for-independent-servers.md)). Pinned exactly. `FirebaseApp` is built from build-time options; no Google Services plugin and no `google-services.json`. |

`firebase-messaging` itself is Apache-2.0. Five `com.google.android.gms:play-services-*` artifacts and `com.google.firebase:firebase-iid-interop` and `firebase-measurement-connector` in its dependency closure declare the Android Software Development Kit License. The [Android Play internal decision](#android-play-internal) covers the audited versions on that track. The general allowlist and strict Gradle license check remain applicable outside that scope. [Android license review](android-license-decisions.md#firebase-cloud-messaging-1856)
