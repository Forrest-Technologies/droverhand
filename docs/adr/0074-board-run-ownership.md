# 0074. Board work uses ordinary runs

- Status: Accepted
- Date: 2026-12-26
- Source: [Issue 2174](https://github.com/Forrest-Technologies/droverhand/issues/2174)

## Context

A bot assignment can outlive a client connection. Replaying a move must never start two paid runs.

## Decision

A [work request](../architecture/26-project-boards.md#ask-a-bot-to-work) records who authorized
which revision for which bot. Pin the project and keep a separate consent generation. Queue an ordinary project run and its attempt together. Allow one
live attempt per card. Recheck the principal, settings, grants and assignee before dispatch, on claim or resume and before gated writes. Cancel revoked work.

## Alternatives considered

A second worker runtime would need its own leases, approvals and recovery. Inferring consent
from assignment alone would let an edit spend someone else's budget.

## Consequences

The run worker owns recovery. The board owns bounded retries after terminal failure and refuses
stale results. A private reply never becomes a shared comment automatically.

## Reopen when

One card needs several concurrent workers with independent budgets.
