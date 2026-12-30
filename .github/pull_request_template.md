Closes #

<!-- Use `Closes #n` only when every acceptance criterion of #n is met. Otherwise replace that line with `Part of #n` and list under it, one per line starting with `- `, the criteria this change does not meet. The issue is closed when a `Closes` pull request merges into develop. A `Part of` pull request leaves it open and posts the list. -->

<!-- Target develop for ordinary work. main is production and receives reviewed promotion PRs from develop. Preserve an explicit dependency base until its prerequisite merges. -->

## What and why

<!-- One thing. If it needs "and", it is probably two pull requests. -->

## How it was verified

<!-- Report what you observed and which checks passed. For UI, include the affected states and any keyboard or touch checks. Use labeled sample data for any PR images. Keep private reference images out of the PR. -->

## Visual changes

<!-- Every visible change requires annotated screenshots before review, including copy, ordering, visibility and server-driven states. Embed screenshots from the running app with labeled sample data. Mark each change directly with a box, circle, arrow or numbered marker. Caption what changed and why. Include the relevant states and layouts, with before and after views for moves, removals or subtle changes. Refresh stale images. If blocked, explain here and keep the PR in draft. For a nonvisual PR, write "No visible change". -->

## Still open in this area

<!-- Paste the output of `scripts/area-status.sh <area>` for the area this change belongs to. If nothing is open, write "none" and the command that showed it. Do not call the area finished while any issue with its label is open. -->

## Checklist

- [ ] Follows `CODE_STYLE.md`; `dotnet build -warnaserror` and `dotnet format --verify-no-changes` are clean
- [ ] Tests added or updated, and `dotnet test` passes
- [ ] New table: ownership class, `IsolateBySpace`, seeder in the isolation suite
- [ ] New package: license checked, row added to `docs/architecture/05-dependencies.md`
- [ ] New adapter or adapter behavior: conformance suite covers it
- [ ] New or changed `sys` function: manifest updated, reason given above
- [ ] No secret, no vendor type outside its adapter, no query outside a tenant scope
- [ ] Every visible change is marked on a current screenshot above and explained, or this PR has no visible change.
- [ ] Interface change: named the user task, audited duplicate controls and content, and reported what worked in the running app at phone and desktop widths, in both themes
- [ ] `docs/architecture` still describes what the code does
- [ ] `README.md`, `docs/roadmap.md` and any doc this touches match the change: shipped work is shown as shipped, a new limit or setting is documented, and nothing is claimed that the code does not do
- [ ] This changes a recorded decision, so an ADR is added or superseded in `docs/adr`
