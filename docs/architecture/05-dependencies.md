# 5. Dependencies

DroverHand is Apache-2.0. Allowed licenses for shipping code are listed in `licenses/allowed.json`:
`Apache-2.0`, `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `PostgreSQL`, and `MS-PL`.
Never ship MPL, GPL, LGPL, or AGPL in serving images.

## Permissive licenses

Permissive licenses in `licenses/allowed.json` are allowed without separate maintainer approval for a package and any component bundled inside it. Notices ship with the distribution.

## Licenses that need approval

Any license outside `licenses/allowed.json` (copyleft such as LGPL/GPL/AGPL/MPL, separate patent terms, CC-BY material that ships, source-available, non-commercial, or missing terms) requires approval from a maintainer other than the author, recorded here or in `docs/architecture/android-license-decisions.md`.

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
