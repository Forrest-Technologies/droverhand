# Builds Drover from source. Nothing here is published as an image (docs/adr/0009).
# Base images are pinned by digest; dependabot proposes new digests.

FROM mcr.microsoft.com/dotnet/sdk:11.0@sha256:2794448a07118a6eaf00f29ab5d2bf44928517ce5ff86505a63a69230374f599 AS build
WORKDIR /src

# Keep peak memory low on a small machine, at the cost of some build time (docs/architecture/13-deployment-and-push.md).
ENV DOTNET_NOLOGO=1 \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_gcServer=0 \
    DOTNET_gcConcurrent=0 \
    MSBUILDDISABLENODEREUSE=1

# Restore is its own layer. It changes only when package versions or project files change.
COPY global.json nuget.config Directory.Build.props Directory.Packages.props ./
COPY tools/Drover.Analyzers/Drover.Analyzers.csproj tools/Drover.Analyzers/
COPY tools/Drover.Analyzers.CodeFixes/Drover.Analyzers.CodeFixes.csproj tools/Drover.Analyzers.CodeFixes/
COPY src/Drover.Contracts/Drover.Contracts.csproj src/Drover.Contracts/
COPY src/Drover.Domain/Drover.Domain.csproj src/Drover.Domain/
COPY src/Drover.Data/Drover.Data.csproj src/Drover.Data/
COPY src/Drover.Engine/Drover.Engine.csproj src/Drover.Engine/
COPY src/Drover.Agents/Drover.Agents.csproj src/Drover.Agents/
COPY src/Drover.Adapters.Anthropic/Drover.Adapters.Anthropic.csproj src/Drover.Adapters.Anthropic/
COPY src/Drover.Adapters.Bland/Drover.Adapters.Bland.csproj src/Drover.Adapters.Bland/
COPY src/Drover.Adapters.LiveAvatars/Drover.Adapters.LiveAvatars.csproj src/Drover.Adapters.LiveAvatars/
COPY src/Drover.Adapters.E2B/Drover.Adapters.E2B.csproj src/Drover.Adapters.E2B/
COPY src/Drover.Adapters.Docker/Drover.Adapters.Docker.csproj src/Drover.Adapters.Docker/
COPY src/Drover.Adapters.Gemini/Drover.Adapters.Gemini.csproj src/Drover.Adapters.Gemini/
COPY src/Drover.Adapters.DataProtection/Drover.Adapters.DataProtection.csproj src/Drover.Adapters.DataProtection/
COPY src/Drover.Adapters.LocalFiles/Drover.Adapters.LocalFiles.csproj src/Drover.Adapters.LocalFiles/
COPY src/Drover.Adapters.Mcp/Drover.Adapters.Mcp.csproj src/Drover.Adapters.Mcp/
COPY src/Drover.Adapters.OpenAICompatible/Drover.Adapters.OpenAICompatible.csproj src/Drover.Adapters.OpenAICompatible/
COPY src/Drover.Adapters.Honcho/Drover.Adapters.Honcho.csproj src/Drover.Adapters.Honcho/
COPY src/Drover.Adapters.GitHub/Drover.Adapters.GitHub.csproj src/Drover.Adapters.GitHub/
COPY src/Drover.Adapters.SearXng/Drover.Adapters.SearXng.csproj src/Drover.Adapters.SearXng/
COPY src/Drover.Adapters.SystemOne/Drover.Adapters.SystemOne.csproj src/Drover.Adapters.SystemOne/
COPY src/Drover.Adapters.Venice/Drover.Adapters.Venice.csproj src/Drover.Adapters.Venice/
COPY src/Drover.Adapters.WebPush/Drover.Adapters.WebPush.csproj src/Drover.Adapters.WebPush/
COPY src/Drover.Client/Drover.Client.csproj src/Drover.Client/
COPY src/Drover.Presentation/Drover.Presentation.csproj src/Drover.Presentation/
COPY src/Drover.Server/Drover.Server.csproj src/Drover.Server/
RUN dotnet restore src/Drover.Server/Drover.Server.csproj

# Only the browser target of the native client is restored and built here: the image needs no phone or desktop app.
COPY src/Drover.Native/Drover.Native.csproj src/Drover.Native/
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
# The WebAssembly linker (emcc) needs python3.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/* \
    && dotnet workload install wasm-tools \
    && dotnet restore src/Drover.Native/Drover.Native.csproj \
        -p:Configuration=Release -p:DroverNativeTargetFrameworks=net11.0-browserwasm

# Only the server's project graph is built: no tests, no app host.
COPY BannedSymbols.txt .editorconfig ./
COPY tools tools
COPY src src
RUN dotnet publish src/Drover.Server/Drover.Server.csproj \
    --no-restore -c Release -o /app/publish \
    -maxcpucount:1 -p:UseSharedCompilation=false -p:BuildInParallel=false

# The browser client goes in the server's web root, which the server serves at / (NativeClient:Path names another
# folder). Keep the managed linker and the WebAssembly optimizer within the container build's memory budget.
RUN DOTNET_GCHeapHardLimit=0x56000000 DOTNET_GCConserveMemory=7 EMCC_CORES=1 BINARYEN_CORES=1 \
    dotnet publish src/Drover.Native/Drover.Native.csproj \
        --no-restore -c Release -f net11.0-browserwasm -o /src/native-publish -warnaserror \
        -p:DroverNativeTargetFrameworks=net11.0-browserwasm -p:EmccLinkOptimizationFlag=-O1 \
        -p:UnoXamlResourcesTrimming=false \
        -maxcpucount:1 -p:UseSharedCompilation=false -p:BuildInParallel=false \
    && mkdir -p /app/publish/wwwroot \
    && cp -a /src/native-publish/wwwroot/. /app/publish/wwwroot/

# The Claude runner (docs/adr/0040): a small service of its own, built apart from the server. Build it with
# `docker compose --profile claude build claude-runner`. It references no other DroverHand project.
FROM mcr.microsoft.com/dotnet/sdk:11.0@sha256:2794448a07118a6eaf00f29ab5d2bf44928517ce5ff86505a63a69230374f599 AS runner-build
WORKDIR /src
ENV DOTNET_NOLOGO=1 \
    DOTNET_CLI_TELEMETRY_OPTOUT=1
COPY global.json nuget.config Directory.Build.props Directory.Packages.props BannedSymbols.txt .editorconfig ./
COPY tools tools
COPY src/Drover.ClaudeRunner src/Drover.ClaudeRunner
RUN dotnet publish src/Drover.ClaudeRunner/Drover.ClaudeRunner.csproj -c Release -o /app/publish

# The provider's command line tool is not in this image. The runner installs it with the provider's own installer into
# the drover-claude-cli volume at the first Claude sign-in, so the image holds only the runner and a server where
# nobody signs in with a Claude plan never fetches the tool (docs/self-hosting.md).
FROM mcr.microsoft.com/dotnet/aspnet:11.0@sha256:ca396ece3f2a2e62c7a03f1d7d710b8bc7e8c9dea5597d091178d9f5bfca13f0 AS claude-runner
WORKDIR /app
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
# curl fetches the installer; ca-certificates lets it and the tool check the provider's certificates.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /opt/claude /var/lib/claude-runner/profiles \
    && chown -R "$APP_UID" /opt/claude /var/lib/claude-runner \
    && chmod 0700 /var/lib/claude-runner/profiles
COPY --from=runner-build /app/publish .
COPY --chmod=0755 src/Drover.ClaudeRunner/install-claude.sh /usr/local/bin/install-claude
ENV HOME=/opt/claude \
    CLAUDE_CODE_VERSION=2.1.332
USER $APP_UID
EXPOSE 8080
ENTRYPOINT ["dotnet", "/app/Drover.ClaudeRunner.dll"]

FROM mcr.microsoft.com/dotnet/aspnet:11.0@sha256:ca396ece3f2a2e62c7a03f1d7d710b8bc7e8c9dea5597d091178d9f5bfca13f0 AS runtime
WORKDIR /app

# The volumes for the key ring and files are created here so they start out writable by the non-root user.
RUN mkdir -p /var/lib/drover/keys /var/lib/drover/files \
    && chown -R "$APP_UID" /var/lib/drover

COPY --from=build /app/publish .

ENV Files__Path=/var/lib/drover/files
USER $APP_UID
EXPOSE 8080
ENTRYPOINT ["dotnet", "Drover.Server.dll"]
