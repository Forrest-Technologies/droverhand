# 0035. Chat waits for three kinds of human input

- Status: Proposed
- Date: 2026-12-05
- Source: [Issue 1413](https://github.com/Forrest-Technologies/droverhand/issues/1413)

Chat can wait for secret entry, screen takeover, or a decision to save a new bot. The existing tool gate still enforces grants and rules. When an ordinary call would need approval, it returns a refusal to the model and the conversation can continue. This supersedes the before-tool approval fallback in [ADR 0026](0026-a-decision-model-may-judge-a-rule.md) for ordinary calls. Uncertain judgments still restrict those calls.

Scheduled prompts normally go to the owner's main conversation. When this bot created the routine in the owner's private side chat, it can send future prompts back to that chat while it remains available and private to the owner. Older schedules that opened a fresh chat for each run now use the main conversation. Explicit quiet checks and daily reviews retain their private check and review behavior.
