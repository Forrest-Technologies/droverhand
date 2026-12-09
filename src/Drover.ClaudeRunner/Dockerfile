# Builds the Claude runner from source (docs/adr/0040). Run from the repository root:
#   docker build -f src/Drover.ClaudeRunner/Dockerfile .
# It references no other DroverHand project. CapRover builds it through captain-definition-claude-runner.
# Base images are pinned by digest; dependabot proposes new digests.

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
