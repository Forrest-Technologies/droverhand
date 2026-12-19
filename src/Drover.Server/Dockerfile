# Builds the retired .NET server from source, for CI only (compose.dotnet.yaml). Run from the repository root:
#   docker build -f src/Drover.Server/Dockerfile .
# The root Dockerfile builds the Python server. Nothing here is published as an image (docs/adr/0009).
# Base images are pinned by digest; dependabot proposes new digests.

FROM mcr.microsoft.com/dotnet/sdk:11.0@sha256:6a14ece77c00a311b43289dd63ba7ae5aec70242374648fb9c32e629a1434f7d AS dependencies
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

# CI exports only the dependency stage. Source compilation always runs under the memory limit.
FROM dependencies AS build
# Only the server's project graph is built: no tests, no app host.
COPY BannedSymbols.txt .editorconfig ./
COPY tools tools
COPY assets/brandkit/03-platforms/web assets/brandkit/03-platforms/web
COPY assets/brandkit/03-platforms/macos/DroverHand.iconset/icon_256x256.png assets/brandkit/03-platforms/macos/DroverHand.iconset/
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

FROM mcr.microsoft.com/dotnet/aspnet:11.0@sha256:ec42ae2b180bd5ac1bb71d9aa746edacde13428a75ebc4d859917742a63edc30 AS runtime
WORKDIR /app

# Take Ubuntu's security updates the published image does not carry yet, such as libc6 2.43-2ubuntu2.8 for
# CVE-2026-136270. Versions are not pinned so a later fix is taken too.
# Remove Ubuntu's unused Pebble supervisor, which is embedded in the base image outside apt.
# hadolint ignore=DL3005
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -f /usr/bin/pebble \
    && rm -rf /var/lib/apt/lists/*

# The volumes for the key ring and files are created here so they start out writable by the non-root user.
RUN mkdir -p /var/lib/drover/keys /var/lib/drover/files \
    && chown -R "$APP_UID" /var/lib/drover

COPY --from=build /app/publish .

ENV Files__Path=/var/lib/drover/files
USER $APP_UID
EXPOSE 8080
ENTRYPOINT ["dotnet", "Drover.Server.dll"]
