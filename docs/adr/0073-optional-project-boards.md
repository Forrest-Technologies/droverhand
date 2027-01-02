# 0073. A project can have one shared board

- Status: Superseded by [0077](0077-project-board-is-the-four-column-plan.md)
- Date: 2026-12-26
- Source: [Issue 2174](https://github.com/Forrest-Technologies/droverhand/issues/2174)

## Context

People and bots need to hand off work without publishing the private conversations that led to it.

## Decision

A [board](../architecture/26-project-boards.md) belongs to one project and shares its space audience.
Members plan on the same cards through the API or explicitly granted built-in tools. Enabling the board
grants no tools. Owners and admins control enablement and deletion.

## Alternatives considered

Mirroring a personal plan would expose private work. A separate board membership list would create
another permission boundary for every project file and conversation.

## Consequences

Cards need their own history, summaries and links. Private run details stay behind audience checks.
The first board has fixed columns and explicit prerequisites.

## Reopen when

Different groups inside one space need separate audiences for project work.
