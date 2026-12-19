# 0058. DroverHand is React clients and a Python server

- Status: Accepted
- Date: 2026-12-19
- Source: Owner decision on [pull request 1835](https://github.com/Forrest-Technologies/droverhand/pull/1835)
- Supersedes [0013](0013-track-the-newest-generally-available-dotnet.md), [0015](0015-one-native-client.md), and the coexistence clauses of [0053](0053-shared-react-client.md) ("Uno release stays in place") and [0055](0055-the-server-is-written-in-python.md). Marks [0001](0001-build-on-agent-framework-in-one-project.md), [0011](0011-repositories-and-services.md), and [0024](0024-providers-are-compiled-in-adapters.md) superseded where they name C# projects.

## Context

The Python server (`backend/drover`) reached parity with the previous server across the v1 HTTP surface, Server-Sent Events, live voice and avatar calls, Expo push, and PostgreSQL row-level security. The shared React and React Native client (`client/`) replaced the browser and mobile interfaces. Maintaining two servers and two client stacks slowed every change.

## Decision

- DroverHand ships the React and React Native client (`client/`) and the Python server (`backend/drover`).
- The previous server and Uno client projects, tests, workflows, and build configuration are removed from the repository after tagging the last commit containing them as `dotnet-final`.
- Existing installations upgrade in place via `backend/drover/upgrade/` (`compose.yaml` and the `platform` image stage in `Dockerfile`). That upgrade path, its key-ring decoder (`dataprotection.py`), and its history checks stay functional for older installs.
- Performance hotspots in the Python server carry `# Rust candidate` comments for future profiling-driven optimization; no Rust code ships yet.

## Consequences

- `compose.yaml` and `Dockerfile` build the Python server and the React browser bundle (`client/dist/browser`), served at `/`.
- CI validates the Python server (`python-backend.yml`), the v1 OpenAPI and SSE contracts (`ci.yml`), the voice socket contract (`contracts/voice/protocol.test.mjs`), and the React client (`client/` `npm run check`).
- Historical ADRs remain as records; `0053`'s "Uno release stays in place" clause no longer applies.
