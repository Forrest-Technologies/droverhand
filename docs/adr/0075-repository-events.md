# 0075. Compiled forge adapters supply repository events

- Status: Accepted
- Date: 2026-12-26
- Source: [Issue 2174](https://github.com/Forrest-Technologies/droverhand/issues/2174)

## Context

Repository hosts deliver changes differently. Many installations cannot receive public callbacks.

## Decision

A [forge adapter](../architecture/26-project-boards.md#react-to-repository-changes) beside the git
host normalizes authenticated deliveries and polling into the same events. Local rules apply only to
explicit shared app installation bindings. Review runs need a separate opt-in. Each adapter passes offline conformance.

## Alternatives considered

A webhook-only design excludes private networks. Forwarding payloads to a bot would make untrusted
input decide what runs. Runtime extensions would execute third-party code inside the server.

## Consequences

Each host needs code, fixtures and a review of its authentication and event identity. The server
must reconcile duplicate and reordered events and keep private credentials out of shared bindings.

## Reopen when

A host cannot supply stable repository identities or authenticated changes.
