# Builds the docker gate from source (docs/architecture/07-sandbox.md). Run from the repository root:
#   docker build -f src/Drover.EngineGate/Dockerfile .
# Base images are pinned by digest; dependabot proposes new digests.

FROM mcr.microsoft.com/dotnet/sdk:11.0@sha256:6a14ece77c00a311b43289dd63ba7ae5aec70242374648fb9c32e629a1434f7d AS build
WORKDIR /src

ENV DOTNET_NOLOGO=1 \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_gcServer=0 \
    DOTNET_gcConcurrent=0 \
    MSBUILDDISABLENODEREUSE=1

COPY global.json nuget.config Directory.Build.props Directory.Packages.props ./
COPY tools/Drover.Analyzers/Drover.Analyzers.csproj tools/Drover.Analyzers/
COPY tools/Drover.Analyzers.CodeFixes/Drover.Analyzers.CodeFixes.csproj tools/Drover.Analyzers.CodeFixes/
COPY src/Drover.EngineGate/Drover.EngineGate.csproj src/Drover.EngineGate/
RUN dotnet restore src/Drover.EngineGate/Drover.EngineGate.csproj

COPY BannedSymbols.txt .editorconfig ./
COPY tools tools
COPY src/Drover.EngineGate src/Drover.EngineGate
RUN dotnet publish src/Drover.EngineGate/Drover.EngineGate.csproj \
    --no-restore -c Release -o /app/publish \
    -maxcpucount:1 -p:UseSharedCompilation=false -p:BuildInParallel=false

FROM mcr.microsoft.com/dotnet/aspnet:11.0@sha256:ec42ae2b180bd5ac1bb71d9aa746edacde13428a75ebc4d859917742a63edc30 AS runtime
WORKDIR /app
COPY --from=build /app/publish .

# The image's own non-root user. The gate holds no secret and writes nothing.
USER $APP_UID
ENTRYPOINT ["dotnet", "Drover.EngineGate.dll"]
