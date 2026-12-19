# 0053. Shared React client and versioned HTTP contract

Proposed for the migration in #1838. Supersedes the framework and client-library requirements of [0015](0015-one-native-client.md) and [0003](0003-one-data-path-for-all-clients.md) for the replacement client only.

## Context

The pilot reused the managed client through a native gateway. This couples every host to a managed runtime and hides transformations that a replacement server must support. The two maintainers want one shared interface and independent server releases.

## Decision

Use one React and TypeScript source tree. Native heads provide lifecycle, secure storage, input, media and files. Browser bindings retain same-origin cookies, antiforgery and the existing content security policy. Device sessions belong to a specific HTTPS origin. Clear credentials, cached data and subscriptions on scope changes as appropriate. Never give a platform head its own business API.

Move the gateway's HTTP operations into a shared TypeScript client against the [versioned contract](../../contracts/openapi/README.md). Keep durable run events over SSE and live calls over WebSockets. No AG-UI migration. Authorization, grants, persistence, orchestration and Microsoft Agent Framework remain server responsibilities. Any server implementation must pass the same boundary tests.

## Consequences

The [baseline](../../client/README.md) preserves the pilot request adapter during migration. Replace it in slices and compare against existing client behavior. The current production client and its verification obligations remain in place. No runtime dependency or replacement release is approved by this decision.

Before switching a target, verify feature and accessibility parity, origin and tenant isolation, reconnection, packaging and license evidence on that target. Exercise real narrow and expanded devices, browsers and desktops. Keep the existing release available until maintainers accept the comparison.
