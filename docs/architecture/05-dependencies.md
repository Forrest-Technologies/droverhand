# 5. Dependencies

Licenses and versions were checked on 2026-11-11 against package metadata and license files. Versions are the newest generally available that fit `net11.0` (previews only for AI libraries, [ADR 0013](../adr/0013-track-the-newest-generally-available-dotnet.md)); `Directory.Packages.props` pins exact versions.

The rule from the handoff, restated as the test applied to each row:

- **Wrapped** when the dependency could realistically be replaced, has more than one provider, or would spread its types through the code.
- **Direct** when it is the platform, or a small library used in one place where the call site is already the seam.

## Interfaces DroverHand owns

All live in `Drover.Domain`. Each has a conformance suite in `Drover.Adapters.Conformance` that every adapter must pass.

| Interface | Purpose | First adapter | Next adapters |
| --- | --- | --- | --- |
| `IAgentRuntime` | Execute a run: agent, tools, approvals, delegation, teams | `Drover.Agents` on Microsoft Agent Framework | None planned. The seam is for testing the engine without a model. |
| `IModelClientProvider` | Turn a model connection into chat and embedding clients, list models with capabilities and prices, test the connection | Any OpenAI-compatible endpoint, Venice, OpenAI on its Responses API, Anthropic through its official package, and Google Gemini (`Drover.Adapters.Gemini`, over `HttpClient` and `System.Text.Json`, no vendor package) | ChatGPT plan sign-in for self-hosted servers; other sign-in adapters. See [15-model-providers.md](15-model-providers.md). |
| `IToolSource` | List tools and call a tool on a connection | MCP over HTTP | MCP over stdio inside a sandbox |
| `ISandboxProvider` | Create, pause, resume, destroy an environment; run commands; read and write files | E2B | Operator's Docker host (`Drover.Adapters.Docker`) |
| `IMemoryStore` | Store and recall long-term memory for a bot | PostgreSQL with `pgvector` (Phase 1) | |
| `IEmbeddingProvider` | Text to vector | Venice and compatible endpoints, through `IEmbeddingGenerator` (Phase 1) | |
| `IDecisionModel`, `IDecisionModelProvider` | Ask a decision model typed questions about a state and get probabilities, to judge a rule written as a sentence ([03-run-lifecycle.md](03-run-lifecycle.md#rules)) | `Drover.Adapters.SystemOne`: the state-and-questions API that TypeSafe, Cloudflare Workers AI, OpenRouter, Microsoft Foundry, and other servers serve ([15-model-providers.md](15-model-providers.md#decision-models)) | A provider whose API is another contract, such as OpenAI's Decisions API, as a second adapter |
| `IMemoryProvider` | Learn from eligible private conversations and recall facts in later runs | `Drover.Adapters.Honcho` over the Honcho v3 API | A provider that passes the memory conformance suite |
| `IWebSearch` | Search the web, for the `web.search` tool | `Drover.Adapters.SearXng`: the operator's own SearXNG instance through its JSON search API, which a self-hoster runs without an account or a key | Venice's search endpoint; any provider with a plain HTTP API and operator key |
| `ISpeechToText`, `ITextToSpeech`, `IRealtimeVoice` | Write down a recording, read text aloud, and hold a live call with a speech-to-speech model ([15-model-providers.md](15-model-providers.md#voice)) | `Drover.Adapters.OpenAICompatible`, for any endpoint that speaks the compatible audio and realtime protocols, with `HttpClient` and `ClientWebSocket` and no added package; the same adapter on its own client serves the server's own speech service | Venice's speech endpoints |
| `IGitHost` | Sign a person in at a git host to find the accounts they may connect, list an account's repositories, and issue a short-lived credential narrowed to one bot's repositories and access ([20-git-hosts.md](20-git-hosts.md)) | `Drover.Adapters.GitHub`: the operator's GitHub App, through GitHub's device flow and REST API | A host with a device flow and narrowed, expiring tokens, such as GitLab or Forgejo, as a second adapter |
| `IPushChannel` | Deliver a wake-up to one subscription | Web Push, which also serves UnifiedPush | Apple relay, Google |
| `IExpoPushChannel` | Deliver a generic Expo wake-up to one token | `Drover.Adapters.ExpoPush` over Expo's HTTP API, no vendor package | |
| `IFileStore` | Store and fetch blobs by key | Local volume | S3-compatible through `AWSSDK.S3` |
| `IEmailSender` | Send account email | SMTP through MailKit (Phase 2) | |
| `ISecretVault` | Protect and reveal secrets by id | ASP.NET Core Data Protection with rows in PostgreSQL | An external key manager for the hosted service |

Thirteen interfaces. Nothing else in the codebase gets an interface "in case"; see the simplicity rule in `AGENTS.md`.

`Microsoft.Extensions.AI` stays inside the model SDK adapter and `Drover.Agents`. `IModelClientProvider` returns a DroverHand-owned `IModelChatClient`; requests, streaming updates, tool declarations, content, usage and citations use Domain records. This is a translation seam, not a replacement for agent sessions, orchestration or tool invocation. A Domain `CompatibleChatClientBuilder` delegate lets Venice compose the shared OpenAI protocol implementation without referencing another adapter. Only `Drover.Adapters.OpenAICompatible` references the OpenAI packages. The shared conversion source is compiled independently inside the two permitted boundary projects.

## Runtime dependencies

| Dependency | License | Maintainer and standing | Use | Wrapped? |
| --- | --- | --- | --- | --- |
| ASP.NET Core, Minimal APIs, Identity, Data Protection, OpenAPI | MIT | Microsoft, part of .NET 11 | Server, sign-in, key ring, API description | Direct. The platform. Data Protection sits behind `ISecretVault` only for secret storage. |
| Entity Framework Core 11 | MIT | Microsoft | Data access, migrations | Direct. The platform. |
| `Npgsql`, `Npgsql.EntityFrameworkCore.PostgreSQL` 11.0.0 | PostgreSQL License (permissive) | Npgsql team, the standard .NET driver | PostgreSQL driver and provider | Direct. PostgreSQL is a settled decision. |
| `Microsoft.AspNetCore.OpenApi` | MIT | Microsoft | The OpenAPI description of the endpoints, served at `/openapi/v1.json` in Development only | Direct. The platform. |
| `Microsoft.AspNetCore.Identity.EntityFrameworkCore` | MIT | Microsoft | The Identity stores on EF Core: the `users` table and its children | Direct. The platform. |
| `EFCore.NamingConventions` | Apache-2.0 | Maintained by an EF Core team member | `snake_case` names | Direct. One line of configuration. |
| Microsoft Agent Framework: `Microsoft.Agents.AI`, `.Abstractions` and `.Workflows` 1.29.0 in use; `.Harness` and preview packages as adopted | MIT | Microsoft. GA since April 2026; weekly releases with breaking changes | The agent runtime, in full: agents, sessions, history, compaction, context providers, skills, workflows, orchestration, approval, telemetry, evaluation | **Built on, inside one project.** `Drover.Agents` holds every framework type. Latest release checked daily, previews allowed, conformance suite as the gate. The adoption map is in [14-agent-framework.md](14-agent-framework.md); the experimental APIs in use are listed below. |
| `Simli` 1.0.0, `tryAGI.WebRTC` 0.2.9 | MIT | tryAGI community | Server-side avatar signaling and media transport | The Simli SDK handles Simli signaling. Both live avatar providers share the WebRTC transport and video decoder in `Drover.Adapters.LiveAvatars`. |
| `ManagedCodecs.H264` and its transitive `ManagedCodecs.Core` 0.19.0 | MIT | Jakob Boman | Managed H.264 decoding | Used inside the avatar adapter with the existing Skia encoder so all clients use the same frame format. |
| `Microsoft.Extensions.AI`, `.Abstractions` and `.Evaluation` 11.1.0 | MIT | Microsoft | Chat types at the agent boundary | Arrives with the framework in `Drover.Agents` and the SDK bridges in `OpenAICompatible` and `Anthropic`; never referenced by `Domain`. |
| `Microsoft.Extensions.AI.OpenAI` 11.1.0, official `OpenAI` client and `System.ClientModel` | MIT | Microsoft and OpenAI | Compatible protocol serialization, tools, streaming and reasoning | Referenced only by `Drover.Adapters.OpenAICompatible`. Venice composes its DroverHand-owned transport delegate. |
| `Microsoft.IdentityModel.JsonWebTokens` 8.23.0, with `Microsoft.IdentityModel.Tokens`, `.Logging` and `.Abstractions` | MIT | Microsoft; the platform's own token handler, active | Checks the ID token a ChatGPT plan sign-in returns: signature against the provider's published keys, issuer, audience, expiry | Direct, in one project: referenced only by `Drover.Adapters.OpenAICompatible`, called only by `OpenAIPlanSignIn`. The keys are fetched by DroverHand's own client through the checked outbound handler, not by the library. |
| `Anthropic` 13.14.0 (official) | Apache-2.0 (13.0.0 and later; earlier releases were MIT) | Anthropic, released several times a week | The `anthropic` kind: the Messages API through its `IChatClient` (`AsIChatClient`), with tool use, adaptive thinking and its signatures, prompt caching, PDF documents and streaming | **Wrapped** by `IModelClientProvider`. Referenced only by `Drover.Adapters.Anthropic` (DRV0007 names it); no type of it leaves that project. Its own retries, timeout and telemetry are switched off, and it is always given the address and the key, so it never takes either from an environment variable. Model lists are read with `HttpClient`, bounded, not with the package. |
| `ModelContextProtocol` 2.4.x | Apache-2.0 | The protocol's project, with Microsoft | MCP client, OAuth | **Wrapped** by `IToolSource`. Its types stop at the adapter. |
| Markdig 1.6.0 | BSD-2-Clause | Alexandre Mutel; the standard .NET markdown library, active | Markdown to a node model in `Drover.Presentation`; parsing a saved conversation's Markdown in `Drover.Engine` so active HTML, image embeds, scriptable links and link reference definitions are neutralized before it is written | Direct. Two call sites: `MarkdownDocument`, which the native `MarkdownView` draws from, and `ConversationExportFiles.NeutralizeMarkdown`, which uses `Markdown.Parse` for its syntax tree and never renders HTML. |
| HtmlSanitizer 11.0.26, with AngleSharp and AngleSharp.Css | MIT, MIT, MIT | Michael Ganss; AngleSharp project. Both active | Sanitize rendered markdown, and an HTML file before it is previewed | Direct. The markdown call site, and `HtmlPreviewSanitizer` in `Drover.Server`. |
| AngleSharp 1.10.1 | MIT | AngleSharp project, active; already in the build through HtmlSanitizer | Parse a page `web.fetch` reads, in `Drover.Engine`, to give the bot its readable text | Direct. One call site, `ReadableText`, which takes HTML text and returns plain text: no AngleSharp type leaves it. It only parses: no request is made and no script runs. |
| `Lib.Net.Http.WebPush` | MIT | Tomasz Peczek; steady releases, no extra crypto dependency on .NET (its one dependency there is the same author's `Lib.Net.Http.EncryptedContentEncoding`, MIT) | Web Push and VAPID | **Wrapped** by `IPushChannel`, referenced only by `Drover.Adapters.WebPush` |
| `Xamarin.Google.Android.Play.App.Update` 2.1.0.21 | MIT bindings. The Play bundle alone admits Google's [Play Core terms](https://developer.android.com/guide/playcore#license) for app-update 2.1.0 and core-common 2.0.4 and [Android SDK terms](https://developer.android.com/studio/terms) for their Play services Tasks and Basement dependencies. | Microsoft bindings, Google SDK | In-app updates through the Play Store | Direct in the Android activity of the Play bundle only. The GitHub APKs use no Play update libraries. The build helper Xamarin.Build.Download 0.11.4 is MIT. |
| `dev.rikka.shizuku` api, aidl, shared and provider 13.1.5 (Maven) | MIT | RikkaApps | Opt-in Android Companion call audio | Wrapped by the local Android bridge. No provider types cross the connector protocol. |
| `androidx.annotation:annotation` 1.3.0 (Google Maven) | Apache-2.0 | AndroidX | Annotations required by the Shizuku artifacts | Direct, Companion Java compilation only |
| `org.unifiedpush.android:embedded-fcm-distributor` 3.1.0 (Maven, unbound) | Apache-2.0 | The UnifiedPush project; active. No proprietary library. It registers directly with the platform push service when the app supplies a VAPID key, which DroverHand does. It also ships an optional relay (the project's own gateway, with a hardcoded VAPID public key) for apps that supply no key of their own | Push on an Android phone with no distributor app installed | Direct, in the native Android build only, behind `IPushRegistration`; no C# calls it. DroverHand passes the server's own VAPID public key, so the distributor registers directly with the platform push service and the optional relay is never used. A wake-up is AES-GCM encrypted to the device key and carries only `{ kind, thread }`, so the relay, when an app does use it, sees ciphertext only. Its Kotlin runtime and coroutines dependencies are already in the app through the platform's Android packages. `DroverEmbeddedPush=false` leaves it out |
| Cronos 0.13.0 | MIT | The Hangfire authors | Parse cron expressions, compute next run | Direct, in `Drover.Engine`. `ScheduleService` checks an expression, refuses one whose times are closer together than the deployment allows, and computes the next time it is due; the scheduler (`ScheduleFiring`) uses the same calculation each time a schedule comes due. |
| PdfPig 0.1.16 | Apache-2.0 | UglyToad and contributors; the established managed PDF reader for .NET, regular releases. Pure managed code, no native parts and no dependencies on .NET 9 or later | Read the text of a PDF a person attaches, page by page, and the picture a scanned page carries | Direct, in `Drover.Engine`. One call site, `DocumentReader`, which is the seam: a small library used in one place, with no account, no network, and no realistic second provider, so a Domain interface and an adapter project would only add a hop. Its types stay in that file (aliases in `GlobalUsings.cs`). It does not draw pages, so a scanned page reaches a model only as the picture it already holds |
| `DocumentFormat.OpenXml` 3.5.1, with `DocumentFormat.OpenXml.Framework` 3.5.1 and `System.IO.Packaging` 10.0.2 | MIT, MIT, MIT | Microsoft (the Open XML SDK, a .NET Foundation project), active | Read the text of a Word, Excel, or PowerPoint file a person attaches | Direct, in `Drover.Engine`, same call site and reason as PdfPig. Every part is opened with `MaxCharactersInPart`, so a small zip cannot unpack into gigabytes |
| `Microsoft.Extensions.Http.Resilience` (Polly underneath) | MIT (BSD-3-Clause) | Microsoft; Polly is an established project | Timeouts, retries, circuit breakers on outbound HTTP | Direct. Configured where each `HttpClient` is registered. |
| `Microsoft.Extensions.Http` | MIT | Microsoft | The client factory, used by the desktop updater in `Drover.Native` for the release lookup and by `Drover.Presentation.Tests` so its fake server hands out a client the way every client in DroverHand is made. Part of the ASP.NET Core shared framework the test project references for the browser tests' small servers; reached everywhere else through the resilience package. | Direct in `Drover.Native` on the desktop target only; through the shared framework in the test project. |
| `NetSparkleUpdater.SparkleUpdater` 3.1.0 | MIT | NetSparkleUpdater maintainers; active cross-platform updater | Check the desktop release feed, enforce strict Ed25519 signatures, download the selected package, and launch its platform installer before restart | Direct in the desktop target only. DroverHand owns the Uno update interface and UI. |
| `SoundFlow` 1.4.2 | MIT (the package's own license file; it carries miniaudio, MIT or public domain, and PortMidi, MIT, as native binaries with their notices) | LSXPrime; active, with releases through 2026 | The microphone and the loudspeaker of the desktop app on Windows, macOS and Linux, through each system's own sound service, with the conversion between the device's format and the 16-bit samples DroverHand uses | Direct in the desktop target only, in `Platforms/Desktop/DesktopAudio.cs`, behind `IAudioCapture` and `IAudioPlayback` of `Drover.Presentation`. `Drover.Native.Desktop.Tests` references it to run that file against a real sound service. Its codecs, effects, MIDI and security parts are not used. |
| `Microsoft.Extensions.TimeProvider.Testing` | MIT | Microsoft | A clock a test moves by hand, so a screen that reads the server every ten seconds, or an upload's timeouts, is tested without waiting. | Direct. Test projects only (`Drover.Presentation.Tests`, `Drover.Adapters.Tests`, `Drover.Engine.Tests`). |
| `Microsoft.Playwright` 1.63.0 | MIT | Microsoft | Drives a real Chromium against the published service worker, the retiring worker for `/native/`, and the HTML file preview, and gives the browser smoke check (`scripts/check-native-browser.mjs`) its Playwright runtime. | Direct. Test project only (`Drover.Presentation.Tests`). Uses an installed Chromium, Chrome or Edge (`DROVER_TEST_CHROMIUM`, `PLAYWRIGHT_CHROMIUM_EXECUTABLE`, a usual path for the system, or Playwright's downloaded Chromium), so no browser is downloaded by a test. The package bundles the Playwright driver and a Node runtime (Apache-2.0 and MIT), about 135 MB in the test output. |
| YamlDotNet 16.3.0 | MIT | Antoine Aubry and contributors; the standard .NET YAML library, active | `ComposeFileTests` reads `compose.yaml` and `compose.proxy.yaml` as data to check the hardening rules | Direct. Test project only. |
| OpenTelemetry .NET | Apache-2.0 | CNCF project | Traces and metrics, exported only if the operator configures an endpoint | Direct. Standard instrumentation. |
| `Microsoft.Extensions.Logging` | MIT | Microsoft | Logging, as the guide requires | Direct. No third-party logger. |
| `CommunityToolkit.Mvvm` 8.4.2 | MIT | Microsoft and the .NET Foundation; active | `ObservableObject`, `[ObservableProperty]`, and `[RelayCommand]` for the view models | Direct, in `Drover.Presentation`. Source generators only: no runtime wrapper worth owning. |
| Uno Platform: `Uno.Sdk` 7.0.22, and through it `Uno.WinUI` and its runtime packages for Skia desktop, WebAssembly, and Android, `Uno.Wasm.Bootstrap`, `Uno.Resizetizer`, `Uno.WinUI.Graphics2DSK`, `Uno.Fonts.*`, `Uno.UI.Adapter.Microsoft.Extensions.Logging`, `Uno.Extensions.Logging.WebAssembly.Console`, `Uno.WinUI.DevServer` (development builds only) | Apache-2.0 | Uno Platform; active, frequent releases | The UI framework of the native client | Direct, in `Drover.Native` only. The SDK version is in `global.json`; it chooses the versions of its own packages. Its design tools and app inspection server are switched off, and two packages it adds that are not open source (`Uno.Sdk.Extras`, under an end-user agreement; `Uno.Settings.DevServer`, with no license stated) are removed from the package list by the project file. |
| `SkiaSharp` 4.157.0 and `SkiaSharp.NativeAssets.Linux.NoDependencies` 4.157.0 | MIT | Microsoft and the Mono project | Make bounded picture previews on the server | Direct in `Drover.Engine`. Only `NativeImagePreview` uses the codec. The Linux binary runs without a system font library. |
| SkiaSharp and HarfBuzzSharp, with their native assets | MIT | Microsoft and the Mono project; active | Drawing and text shaping under the native client. DroverHand draws the icons, the bot characters, the yard, and the live states with SkiaSharp directly | Arrive with the platform. Used directly through `SKCanvasElement` in `Drover.Native/Controls`. |
| `Tmds.DBus.Protocol` 0.92.0 | MIT | Tom Deseyn. Active, low-level D-Bus client already shipped by the Linux desktop runtime | Linux desktop notifications through the session bus notification service, including selection and close signals; and the screen's Linux checks (the accessibility service on the session bus, the lock on the system bus) | Direct in `Drover.Native`, at two platform-specific call sites (`DesktopNotificationSink`, `LinuxSessionBus`). The protocol client replaces direct calls to libraries with disallowed licenses. |
| `Uno.Diagnostics.Eventing` 2.0.1, `Uno.icu-wasm`, `Uno.icu-macos`, `Uno.icu-win` 77.4.1, `Tmds.DBus.Generator` 0.92.0 | No license in the package metadata. Their repositories state Apache-2.0, Apache-2.0 for the packaging of ICU (itself under the Unicode license), and MIT | Uno Platform; Tom Deseyn | Arrive with the platform: its event tracing, the Unicode data its text layout needs, and a build-time generator for the Linux desktop | **Reviewed exact-version metadata corrections** in `licenses/allowed-exceptions.json`; these augment missing NuGet metadata rather than excluding packages from checking. ICU packaging was checked at tag 77.4.1 (`f887e003`); its Dockerfile builds ICU 77.1, whose full Unicode V3 and third-party notices ship in `Assets/Licenses`. Eventing's Apache license is unchanged across its release history. The D-Bus generator's MIT license is pinned to its package repository commit `282acebc`. Upstream permalinks and reasons are in each correction. Use `-override licenses/allowed-exceptions.json` when checking `Drover.Native.slnx`. |
| `Microsoft.Identity.Client.Extensions.Msal` 4.92.0, with `Microsoft.Identity.Client` 4.92.0, `Microsoft.IdentityModel.Abstractions` 8.14.0 and `System.Security.Cryptography.ProtectedData` 4.5.0 | MIT | Microsoft, the identity library team; active, monthly releases | The desktop app's credential store: one API over the macOS Keychain, the Linux Secret Service (libsecret) and DPAPI on Windows, with a probe that tells when a computer has none. Only its `Storage` type is used; none of the sign-in library is | Direct, in `Drover.Native` on the desktop head only, at one call site (`Platforms/Desktop/SystemSecrets.cs`), and in `Drover.Native.Desktop.Tests`. Writing the three interops by hand was the alternative; this is the maintained one. |
| Aspire hosting packages | MIT | Microsoft | Local development only | Direct. Not referenced by anything that ships. |
| Inter 4.1 (variable), JetBrains Mono 2.304 (regular, medium) | SIL OFL 1.1, the one license outside the code list, accepted for fonts only | Their respective projects | UI and monospace type. Nothing loads from another host. The native client bundles them as TrueType in `Drover.Native/Assets/Fonts`, with each license file beside them: Inter as the static regular, medium, and semibold files and the display semibold, because its renderer does not vary a font along an axis. | Assets |
| Noto Color Emoji, version `2.055;GOOG;noto-emoji:20260909:d95d1b76f2c62771c34acbbcd7269145e8398e10` | SIL OFL 1.1, accepted for fonts by the owner's 2026-11-21 decision on [issue 361](https://github.com/Forrest-Technologies/droverhand/issues/361) | Google, the Noto project | A color emoji font for typed emoji, which do not draw in the browser build without one. Downloaded from `https://raw.githubusercontent.com/google/fonts/main/ofl/notocoloremoji/NotoColorEmoji-Regular.ttf` (original SHA-256 `4d82a18d8d95f60ba883ce242bbadbf84a576e987745dd7ba38d71c67cff2d73`). The bundled copy has the unused 20,288,281 byte OpenType SVG table removed, leaving `COLR`, `CPAL`, `glyf`, `loca`, `hmtx` and `vmtx`, which is what a Skia text stack draws; it is 5,044,436 bytes with SHA-256 `cfb9eec2d2feef7983f6caf293b7cdd4a7030b5404110da54a7b40357a0f95a6`. The licence has no reserved font name and ships as `NotoColorEmoji-LICENSE.txt` beside the font. The font is an asset only in this layer and is kept out of the browser worker's shell list so a first visit does not fetch it; drawing emoji is a separate layer. | Assets |

### Experimental APIs in use

Each experimental API DroverHand uses, so one that changes is easy to find. The diagnostic is allowed only in the projects named, with a comment explaining either the project allowance or a locally scoped pragma.

| API | Diagnostic | Where | Why |
| --- | --- | --- | --- |
| `Microsoft.Agents.AI.AgentSessionStore` | MAAI001 | `Drover.Agents` (`PostgresAgentSessionStore`), `Drover.Adapters.Tests` | The framework's session store abstraction, implemented on `agent_sessions` |
| `Microsoft.Agents.AI.AgentSessionStoreKey` | MAAI001 | Same | The thread key with agent, space and audience partitions |
| `OpenAI.Chat.ChatCompletionOptions.ReasoningEffortLevel`, `ChatReasoningEffortLevel` | OPENAI001 | `Drover.Adapters.OpenAICompatible` (`ProtocolChatClient`), locally scoped pragma | Preserves provider `max` and `minimal` effort values missing from the framework enum. Exact whole/streamed request fixtures pin this SDK seam. |

The tool approval types (`ApprovalRequiredAIFunction`, `ToolApprovalRequestContent`, `ToolApprovalResponseContent`) were experimental when the design was written and are stable in `Microsoft.Extensions.AI` 10.11.0.

Phase 1 and 2 additions, already checked:

| Dependency | License | Standing | Use | Wrapped? |
| --- | --- | --- | --- | --- |
| `Pgvector.EntityFrameworkCore` | MIT | Single maintainer, slow but stable. Not yet verified against EF Core 10; test before adopting, fall back to raw SQL for the one vector query | Memory search | Behind `IMemoryStore` |
| `AWSSDK.S3` | Apache-2.0 | Amazon | Object storage for the hosted service | Behind `IFileStore` |
| MailKit | MIT | Jeffrey Stedfast, the standard .NET mail library | SMTP | Behind `IEmailSender` |
| OpenIddict | Apache-2.0 | Kévin Chalet, active | Only if DroverHand must act as an OAuth server for third-party clients | Direct if adopted |

No library is used for E2B or for Apple's push service. Neither has an official or well-adopted .NET client, and both are small HTTP APIs. DroverHand owns those clients inside their adapter projects. See [07-sandbox.md](07-sandbox.md) and [13-deployment-and-push.md](13-deployment-and-push.md).

`Drover.Adapters.Honcho` uses the ASP.NET Core shared framework for the HTTP client factory, options, and a bounded session provisioning cache. Its Honcho v3 requests use `System.Text.Json` without a vendor SDK.

`Drover.Adapters.SearXng` adds no package either. It uses `System.Net.Http`, `System.Text.Json`, and the client factory that arrives with `Microsoft.Extensions.Http.Resilience`, and it is the only project that knows SearXNG's request and answer shapes.

`Drover.Adapters.GitHub` adds no package. It uses `System.Net.Http`, `System.Text.Json`, `System.Security.Cryptography` for the app's RS256 token, and the client factory that arrives with `Microsoft.Extensions.Http.Resilience`. It is the only project that knows GitHub's device flow, installation and token shapes. GitHub's own .NET client is not used: the adapter makes five calls, and the client would put its types beside DroverHand's for no gain.

`Drover.Adapters.SystemOne` adds no package. It uses `System.Net.Http`, `System.Text.Json`, and the client factory that arrives with `Microsoft.Extensions.Http.Resilience`, and it is the only project that knows the state-and-questions API's request and answer shapes and each provider's address, header and envelope. The API is small: one POST with a JSON body, and no provider ships a .NET client for it.

`Drover.Adapters.Bland` adds no package. It uses `System.Net.Http`, `System.Text.Json`, and the client factory that arrives with `Microsoft.Extensions.Http.Resilience`, and it is the only project that knows Bland's calls API. Bland ships no .NET client.

`Drover.Adapters.E2B` adds no package. It uses `System.Net.Http`, `System.Text.Json`, and `Microsoft.Extensions.Http.Resilience`, which is already central, and it is the only project that talks to E2B: its control plane, its in-sandbox daemon, and their JSON shapes are internal to it.

`Drover.Adapters.Docker` adds one package, `Microsoft.Extensions.Http`, which is already in the shared framework's reach and carries the client factory. It talks to the Docker Engine API with `System.Net.Http` and `System.Text.Json`, and opens the one hijacked connection per command itself, because `HttpClient` cannot half-close a stream. No Docker client library is used: the adapter calls about fifteen endpoints, and a library would bring the whole engine surface (and its dependency graph) into the one project that must never reach most of it.

The `docker-gate` service in `compose.yaml` is built from `src/Drover.EngineGate`, which references no package and no project: the shared framework only. The `docker-proxy` service in `compose.yaml` runs a container image, not a library:

| Image | License | Standing | Use | Pinned |
| --- | --- | --- | --- | --- |
| `ghcr.io/wollomatic/socket-proxy` 1.14.0 | MIT | One maintainer, active, small Go program with no dependencies beyond the standard library | Forwards the Docker calls the sandbox adapter makes and refuses all others, so the server never holds the engine's socket | By digest, as `ntfy` is |

The desktop app's screen layer runs one program it does not build, as a child process over MCP stdio, not a library ([ADR 0042](../adr/0042-the-screen-runs-through-a-pinned-driver.md)). It is not a NuGet package and is not bundled: the app fetches it the first time a person turns on "Let bots use this screen" ([22-your-own-computer.md](22-your-own-computer.md), "The driver"):

| Program | License | Standing | Use | Pinned |
| --- | --- | --- | --- | --- |
| cua-driver (trycua/cua `libs/cua-driver`), default MIT driver only; the AGPL-3.0 perception extension is never fetched | MIT | Trycua, active, frequent releases; macOS parts use private system interfaces that system updates can break | Reads windows and their accessibility trees and drives input on the person's own desktop. Offered on Windows; macOS and Linux wait for their checks | Version 0.73.1, the `cua-driver` package of the Python package index (license checked in that version's package metadata: MIT). `src/Drover.Native/Platforms/Desktop/Screen/driver.json` pins each system's package and each program file in it by SHA-256 and size; every file is checked before every start; telemetry, the update check and the script runner are off. Used at one place, `Platforms/Desktop/Screen/CuaDriverScreen.cs`. macOS bundle signature check comes with macOS |

## Test and build dependencies

The Linux AppImage build uses [appimagetool 1.9.1](https://github.com/AppImage/appimagetool/tree/1.9.1) (MIT) to package the existing Linux publish output. Both the tool and the [20251108 type-2 launcher](https://github.com/AppImage/type2-runtime/tree/20251108) are checksum-pinned. The launcher is a separate executable outside the DroverHand app. Its upstream license and notices, including libfuse's LGPL 2.1 terms, ship inside the AppImage under `usr/share/licenses/appimage`. The [launcher source and build instructions](https://github.com/AppImage/type2-runtime/blob/20251108/BUILD.md) identify the code needed to build a replacement runtime. Extract the DroverHand AppDir with `--appimage-extract` and use the replacement with appimagetool's `--runtime-file`.


| Dependency | License | Standing | Use |
| --- | --- | --- | --- |
| xUnit v3 | Apache-2.0 | xUnit project, active | Test framework |
| `xunit.v3.extensibility.core` | Apache-2.0 | xunit project, active | Lets `Drover.Adapters.Conformance`, a library of abstract suites, use `[Fact]` without being a test executable (`xunit.v3` refuses a library) |
| `ModelContextProtocol.AspNetCore` 2.4.x | Apache-2.0 | The protocol's project, with Microsoft | Test only (`Drover.Adapters.Tests`): the protocol library's own server, so the tool source conformance suite runs over real HTTP against real servers of both protocol generations. Never referenced by a shipping project. |
| AwesomeAssertions | Apache-2.0 | Community fork, active | Assertions |
| NSubstitute | BSD-3-Clause | Community, active | Test doubles |
| Testcontainers, `Testcontainers.PostgreSql` | MIT | Active | Real PostgreSQL in tests |
| `Microsoft.AspNetCore.Mvc.Testing` | MIT | Microsoft | API tests |
| coverlet | MIT | .NET Foundation | Coverage |
| `Microsoft.CodeAnalysis.BannedApiAnalyzers` | MIT | Microsoft | Enforce the banned calls in `CODE_STYLE.md` |
| `Microsoft.EntityFrameworkCore.Design`, `dotnet-ef` | MIT | Microsoft | Generate migrations. The design package is private to `Drover.Data`; the tool is pinned in `dotnet-tools.json`. |
| `Microsoft.CodeAnalysis.CSharp` | MIT | Microsoft | Build `Drover.Analyzers`. Version 5.9.0, so `Drover.Analyzers` needs a compiler with Roslyn 5.9 or newer; SDK 11.0.100 ships 5.12. The SDK 10.0.115 compiler (Roslyn 5.0) refuses to load them (CS9057), which is why this repository needs SDK 11. `Drover.Data` privately overrides CSharp and CSharp.Workspaces to 5.9.0 for EF Core 11 design tooling |
| `Microsoft.CodeAnalysis.CSharp.Workspaces` | MIT | Microsoft | Build `Drover.Analyzers.CodeFixes`. Kept out of `Drover.Analyzers` because the compiler hosts analyzers and must not load Workspaces (RS1038) |
| `Microsoft.CodeAnalysis.CSharp.Analyzer.Testing`, `.CSharp.CodeFix.Testing` | MIT | Microsoft (Roslyn SDK) | Run analyzers and code fixes over source samples in `Drover.Analyzers.Tests`. The xUnit verifier packages are v2 only, so the tests use the default verifier. Samples compile against the running runtime, so nothing is downloaded. They pull in `Microsoft.VisualStudio.Validation`, MIT by URL only, mapped in `licenses/url-mappings.json` |
| `System.Security.Cryptography.Pkcs` | MIT | Microsoft | Not used directly. Pinned to 11.0.0 because the Roslyn testing packages ask for 9.0.6, which has known vulnerabilities |
| `Microsoft.Bcl.Cryptography` | MIT | Microsoft | Not used directly. Pinned to 11.0.1 because `Microsoft.IdentityModel.Tokens` asks for 10.0.2, which has known vulnerabilities |

## React migration inputs

[Client lockfile](../../client/package-lock.json) inputs for isolated development under [ADR 0053](../adr/0053-shared-react-client.md). These packages do not enter a shipping target. The bundle check examines reachable JavaScript package metadata only. Tooling and native libraries still require separate review before adoption.

| Input | License | Maintainer | Use |
| --- | --- | --- | --- |
| React 19.3.0 and React Native 0.88.2 | MIT | React and React Native contributors | Direct shared views and host registration |
| Metro 0.87.4, @react-native/metro-config and @react-native/babel-preset 0.88.2 | MIT | Metro and React Native contributors | Direct development bundler, resolver and transforms |
| graceful-fs 4.2.11 | ISC | Isaac Z. Schlueter and contributors | Transitive through jest-util in Metro. Pin the ISC version because 4.2.12 changed to BlueOak-1.0.0. |
| TypeScript 5.9.3 and @types/react 19.3.4 | Apache-2.0 and MIT respectively | Microsoft and DefinitelyTyped contributors | Direct static checks and React declarations |
| Scratch `react-native-web` 0.21.2 and `react-dom` 19.3.0 for the opt-in browser build | MIT | React Native for Web and React contributors | Isolated Metro web bundle only. Pinned in `client/browser/scratch/package-lock.json`. Not added to `client/package.json` and not a shipping dependency |

## Android host for the shared React client

Direct Maven dependencies of `client/android`. Versions are pinned in `client/android/gradle/libs.versions.toml`. `./gradlew :app:verifyAndroidDependencyLicenses` checks resolved POM licenses, including parents, against `licenses/allowed.json`. Release and debug builds package `THIRD-PARTY-NOTICES.txt` from the audit inventory and vendored upstream texts. A release build writes a CycloneDX SBOM for that version. Distribution preflight fails closed while any `#1836` review is still pending. None of that packaging grants a license approval.

| Dependency | License | Maintainer and standing | Use | Wrapped? |
| --- | --- | --- | --- | --- |
| `com.squareup.okhttp3:okhttp` 4.9.2, with Okio 2.9.0 | Apache-2.0 | Square; this is the version `react-android` 0.88.2 already resolves | Streaming HTTP for the opt-in live Android entry: readable response body, cancellation, no cookie jar, redirects left to the caller | Direct. The platform's `HttpURLConnection` collapses duplicate `Set-Cookie` headers. OkHttp is already on this classpath through React Native. |

## Apple host for the shared React client

The opt-in host in `client/apple` links the same React Native 0.88.2 and Hermes 260318099.0.5 Apple frameworks already reviewed for the isolated pilot. Archive hashes are in `client/apple/frameworks.sha256`. Those binaries stay outside the repository. Native notices and the remaining Boost, LLVM, and Hermes terms stay under [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). The development host and the unsigned `ai.droverhand.client` staging candidate package notices for inspection. Neither grants a release exception. Distribution preflight fails closed while any Apple `#1836` review or signing gate remains.

Apple push registration in `client/apple/Push` uses the system `UserNotifications` framework and the documented Expo push-token endpoint. It adds no npm or CocoaPods package. `expo-notifications` is not used: that package needs the Expo modules runtime and CocoaPods, which this custom host does not have.

## Considered and rejected

| Dependency | Reason |
| --- | --- |
| FluentAssertions 8 and later | Commercial license since January 2025 |
| MediatR, AutoMapper | Commercial license since July 2025. Not needed: endpoints call engine services directly; mapping is hand-written extension methods |
| MassTransit 9 | Commercial since January 2026. Not needed: jobs are rows in PostgreSQL |
| TickerQ | Commercial since 2026-10-25 |
| Hangfire | LGPL-3.0 core |
| Quartz.NET | Apache-2.0 and healthy, but runs already are durable jobs with leases; a second job system would duplicate that. Cronos covers the cron math. |
| Verify | Binaries carry a maintenance fee agreement since September 2026 |
| Moq | License is fine; trust was damaged by the 2023 telemetry episode. NSubstitute instead. |
| SonarAnalyzer.CSharp | Source-available license since November 2024 |
| StyleCop.Analyzers | Stable release dates from 2019; its rules disagree with the style guide in several places |
| Duende IdentityServer | Commercial |
| ImageSharp | Split license with a revenue threshold. Usable today, but SkiaSharp avoids the question. |
| Blazorise, QuestPDF, EPPlus | Commercial or non-commercial-only |
| MinIO .NET client | No release in a year and the server project was archived. `AWSSDK.S3` talks to any S3-compatible store. |
| The community E2B package | Small and low adoption. Used as a reference only. |
| A component library for the UI | See [09-design-direction.md](09-design-direction.md) |
| SignalR for run streaming | Fine platform piece, but reconnect does not replay; Server-Sent Events give resume from a cursor for free |

## License policy, enforced

- Allowed: Apache-2.0, MIT, BSD-2-Clause, BSD-3-Clause, ISC, PostgreSQL, MS-PL, SIL OFL 1.1 (fonts), Unicode.
- Everything else fails the license check in CI, including LGPL, GPL, MPL, any source-available license, and any package with no license expression.
- Adding a package means: add it to `Directory.Packages.props`, add a row to this file with license, maintainer, and wrapped-or-direct reason, and let the license check pass. `AGENTS.md` states this.
- Transitive packages are checked too. An exception needs an entry in `licenses/allowed-exceptions.json` with a reason, which a reviewer sees.

## Python backend

The backend pins resolved versions and artifact hashes in `backend/uv.lock`. The runtime exceptions approved for this migration cover Python's PSF and CNRI licenses, Pillow's MIT-CMU license and cffi's MIT-0 license. Two MPL-2.0 packages are approved for the development environment only, and the license check fails if either reaches a serving image. They apply to the packages identified below and do not change the .NET allowlist.

| Package | License | Maintainer | Use |
| --- | --- | --- | --- |
| CPython 3.13 | PSF-2.0 and included historical Python notices | Python Software Foundation | Server and worker interpreter |
| typing_extensions 4.16.0 | PSF-2.0 | Python typing team | Type definitions required by the framework |
| aiohappyeyeballs 2.7.1 | PSF-2.0 | aio-libs | Address selection in the aiohttp transport |
| regex 2026.12.10 | Apache-2.0 AND CNRI-Python | Matthew Barnett | Bounded rule matching and framework dependency |
| Pillow 13.0.0 | MIT-CMU | Pillow maintainers | Decode a single PNG, JPEG or WebP frame in a separate process and emit a bounded metadata-free PNG |
| cffi 2.1.1 | MIT-0 | Armin Rigo and Maciej Fijalkowski | Native binding layer required by cryptography |
| certifi 2026.11.20 (development only) | MPL-2.0 | Kenneth Reitz and the certifi maintainers | Certificate bundle required by the httpx test client. Never installed in a serving image |
| pathspec 1.1.1 (development only) | MPL-2.0 | Caleb P. Burns | File matching required by mypy. Never installed in a serving image |
| pypdf 7.4.1 | BSD-3-Clause | py-pdf maintainers | Inspect bounded PDF pages in a disposable parser process with external decoding disabled |
| agent-framework-core 1.29.0 | MIT | Microsoft | Wrapped by the agent runtime for model calls, governance and session state |
| fastapi 0.168.3 | MIT | FastAPI maintainers | ASGI routes and request validation |
| anyio 4.16.0 | MIT | AnyIO maintainers | Protects PostgreSQL listener cleanup when an ASGI client disconnects |
| uvicorn 0.58.0 | BSD-3-Clause | Encode | ASGI process entry point |
| pydantic 2.14.4 | MIT | Pydantic | Wire contracts and validation |
| asyncpg 0.32.0 | Apache-2.0 | MagicStack | Wrapped by tenant-scoped PostgreSQL transactions |
| cryptography 51.0.1 | Apache-2.0 OR BSD-3-Clause | PyCA | Vault, tickets and push encryption |
| aiohttp 3.14.5 | Apache-2.0 AND MIT | aio-libs | Bounded streaming and provider clients |
| yarl 1.25.1 | Apache-2.0 | aio-libs | Structured HTTP URLs |
| websockets 17.4 | BSD-3-Clause | Aymeric Augustin | WebSocket upgrades in uvicorn for live calls, cellular media and run streams. The faster of the two implementations uvicorn supports, by measured throughput |
| aioice 0.15.1 (`media` extra) | BSD-3-Clause | Jeremy Lainé | ICE for live avatar media, wrapped by `drover.voice.media_peer` with the outbound address rule |
| pylibsrtp 1.1.0 (`media` extra) | BSD-3-Clause | Jeremy Lainé | SRTP for live avatar media. Its wheel links libsrtp 2.8.2 (BSD-3-Clause) and OpenSSL 3.5.9 (Apache-2.0) |
| pyOpenSSL 26.5.1 (`media` extra) | Apache-2.0 | PyCA | DTLS handshake and SRTP key export over cryptography's OpenSSL |
| dnspython 2.9.2 (`media` extra) | ISC | Bob Halley | Required by aioice. Candidate names are never resolved, so no query is sent |
| ifaddr 0.2.0 (`media` extra) | MIT | Stefan C. Mueller | Required by aioice. Media binds the default-route address only |
| OpenH264 2.6.0 (API image only, not a Python package) | BSD-2-Clause | Cisco Systems | Decodes live avatar H.264 in a confined child process, loaded with `ctypes` as a separate shared library |

### Live avatar media

The `media` extra and OpenH264 are installed in the API image only. The worker, engine gate and Claude runner images do not carry them, and a call that asks for a face there is answered `avatar_unavailable`.

`backend/build-openh264.sh` builds OpenH264 from the source commit `652bdb7719f30b52b08e506645a7322ff1b2cc6f` (tag `v2.6.0`) and checks the commit before compiling. The decoder refuses any library older than 2.6.0. The image keeps the license text at `/usr/share/licenses/openh264/LICENSE`. `DROVER_OPENH264_LIBRARY` names the library file, so an operator can supply another build of the same interface.

The BSD-2-Clause license covers copyright only. Cisco's separate patent arrangement applies to the binary Cisco distributes and that each user downloads, not to a library built from source or shipped inside an image. An operator who needs that arrangement downloads Cisco's binary and points `DROVER_OPENH264_LIBRARY` at it. No FFmpeg, PyAV, GPL, LGPL or MPL component is added for media.

### Compiled libraries inside wheels

A wheel's metadata names the license of its Python package only. `backend/checks/licenses.py` therefore keeps a reviewed list, per exact wheel version, of the compiled third-party parts each installed wheel carries, read from the Linux x86-64 wheel's files. The check fails when a wheel holds compiled files and has no entry, when a library file is not named in its entry, and when a part's license is outside the allowlist and has no approved exception.

The review found these parts under licenses outside the allowlist. None puts copyleft or reciprocal terms on this project. The owner approved each as an exception for the exact wheel version, part and license, recorded in `NATIVE_EXCEPTIONS`. The mypy and librt entries are approved for the development environment only, and the check fails if either reaches a serving image. A part under GPL, AGPL, a source-available license or a linked-in LGPL library is not covered by that approval.

| Wheel | Part | License |
| --- | --- | --- |
| Pillow 13.0.0 | FreeType | FTL (offered as FTL or GPL-2.0-or-later) |
| Pillow 13.0.0 | bzip2, linked into FreeType | bzip2-1.0.6 |
| Pillow 13.0.0 | HarfBuzz | MIT-Modern-Variant |
| Pillow 13.0.0 | libjpeg-turbo | IJG AND BSD-3-Clause AND Zlib |
| Pillow 13.0.0 | liblzma | 0BSD |
| Pillow 13.0.0 | libpng | libpng-2.0 |
| Pillow 13.0.0 | LibTIFF | libtiff |
| Pillow 13.0.0 | libXau and libXdmcp | MIT-open-group |
| Pillow 13.0.0 | libxcb | X11 |
| Pillow 13.0.0 | zlib-ng | Zlib |
| pydantic-core 2.50.5 | icu_normalizer crate | Unicode-3.0 |
| mypy 1.20.2 and librt 0.17.0 (development only) | Argument parsing from CPython | PSF-2.0 |

Pillow's wheel also carries libavif with libaom and dav1d (BSD-2-Clause, libaom with the Alliance for Open Media Patent License 1.0), libyuv, libwebp and Zstandard (BSD-3-Clause, Zstandard offered as BSD-3-Clause or GPL-2.0-only), Brotli, Little CMS and Raqm (MIT) and OpenJPEG (BSD-2-Clause). It does not carry FriBiDi or libimagequant.
