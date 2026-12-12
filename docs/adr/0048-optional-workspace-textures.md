# 0048. Allow subtle motion in a background chosen on this device

- Status is proposed. This amends the motion restriction in [0020](0020-a-family-of-themes.md).
- Date is 2026-12-12.

## Context

People want to personalize a workspace they keep open all day. A moving background can also distract a reader or look like an activity signal. A tablet and a desktop may need different settings even for the same account.

## Decision

The workspace follows the theme until a person chooses a background in Appearance. Plain removes the texture. Dots, grid and ruled lines stay still. Two additional choices slowly vary the opacity of dots or a grid. A theme file or an account update cannot opt a device into continuous motion.

Only the cached texture changes opacity, over ten theme breath durations per cycle. It uses the line color, carries no status, receives no input and stops when unloaded. Reduced motion keeps the selected pattern still. Activity indicators still stop when work ends.

## Consequences

The client stores one bounded choice in device settings. Unavailable storage leaves the choice in effect for this session. Unrecognized values fall back to the theme. No new server setting or theme-file field is needed.
