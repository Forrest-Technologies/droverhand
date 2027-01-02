# 0081. Projects may use two narrow visual departures from DESIGN.md

- Status: Accepted
- Date: 2027-01-02
- Narrow exception to [DESIGN.md](../../DESIGN.md) and [0061](0061-quiet-workspace.md).
- Source: [Issue 2281](https://github.com/Forrest-Technologies/droverhand/issues/2281), part of [Issue 2278](https://github.com/Forrest-Technologies/droverhand/issues/2278), [Projects Hub proposal](../proposals/projects-hub/plan.md)

## Context

[DESIGN.md](../../DESIGN.md) records the shipped quiet workspace: light means live, and one visible action per job. Projects needs two facts a person decides with: milestone readiness, and how large or uncertain the open work is. Focus this week also needs the same three projects to stay findable in All projects. [ADR 0061](0061-quiet-workspace.md) keeps Front Office opening on conversations.

## Decision

Projects may depart from [DESIGN.md](../../DESIGN.md) in two narrow ways.

The first departure is a visualization exception scoped strictly to Projects. A static horizontal segmented readiness bar sits with the exact fraction in words (`met of total`). At zero criteria the bar is suppressed and the words are `No criteria yet`. The readiness bar is strictly static and non-interactive: it has no button role and no focus stop, and it is exposed through its paired textual fraction. Clickable complexity shape filter bars sit with item filters on Project Overview and Plan. Only those clickable complexity bars take button semantics, the keyboard focus ring in `text-2`, and a 44 px touch target. Both visualizations use Front Office tokens, carry zero idle animation, invent zero percentages, hours, or scores, and never rely on color alone. Live `ion` and `violet` motion stay exclusive to active runs and active external build sessions in Crew and builders in flight, matching Light means live in [DESIGN.md](../../DESIGN.md#the-one-idea).

The second departure keeps focused projects (at most three) in place inside the quiet phase-grouped All projects lookup index on desktop Portfolio, while Focus this week also shows them. The index row omits a duplicate pin button, so two controls do not compete for one job. On a 360 px phone, focused rows collapse into a `Focused (N)` summary group inside All projects so the same rows are not repeated down the page.

[DESIGN.md](../../DESIGN.md) and [09-design-direction.md](../architecture/09-design-direction.md) stay untouched until the Projects interface ships, because [DESIGN.md](../../DESIGN.md) records the current shipped interface (`AGENTS.md` §12). The cross-reference to this ADR lands with the interface pull request, alongside the implemented components and annotated screenshots.

Every other [DESIGN.md](../../DESIGN.md) rule stays binding: dark-first tokens, 4.5:1 contrast, sentence case, monospace only for machine text, two frames deep at most, 360 px layout, keyboard and reduced-motion parity, and zero competing product names. An external build target shows the operator-chosen name and a generic kind badge such as `MCP builder` or `Cloud builder`.

## Alternatives considered

- Keep readiness as a number with no bar. Lost: a person scanning several projects needs the fraction and a static shape they can read at a glance.
- Animate the readiness or complexity bars. Lost: motion is reserved for live work.
- Hide focused projects from the desktop All projects index. Lost: the index is the lookup surface, and removing a focused project from it makes the project harder to find.
- Repeat the pin control on the index row. Lost: two controls would compete for one job.
- Revise [DESIGN.md](../../DESIGN.md) in this decision. Lost: that file records the shipped interface, and the Projects screens are not shipped yet.

## Consequences

Projects can show readiness and complexity without inventing scores, and a person can still find a focused project in All projects. The visualization exception does not travel to other screens. Until the interface pull request lands, [DESIGN.md](../../DESIGN.md) stays the record of the shipped look, and this ADR is the record of the two allowed departures.

## Reopen when

Another screen needs the same bars, readiness needs a live or animated treatment, Focus grows past three projects, or the shipped Projects interface no longer matches these two departures.
