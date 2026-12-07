namespace Drover.Adapters.Conformance.Sandboxes;

/// <summary>
/// One call an adapter made to its provider, in the adapter's own terms. <paramref name="Name"/> says what it was, for
/// a failure message; <paramref name="Changes"/> is true unless the call only read the provider's record.
/// </summary>
public sealed record SandboxCall(string Name, bool Changes);

/// <summary>
/// A sandbox provider wired for one scenario: canned answers offline, the real service live. <see cref="Spec"/> is what
/// the scenario creates, <see cref="DesktopSpec"/> is a spec with a screen (null when the adapter claims no desktop),
/// <see cref="WorkFolder"/> is a folder the sandbox's user may write in, <see cref="Calls"/> returns what the adapter
/// has asked of its provider so far, and <see cref="Wait"/> lets time pass: a real delay live, nothing offline.
/// </summary>
public sealed record SandboxUnderTest(
    ISandboxProvider Provider,
    SandboxSpec Spec,
    SandboxSpec? DesktopSpec,
    string WorkFolder,
    Func<IReadOnlyList<SandboxCall>> Calls,
    Func<TimeSpan, Task> Wait);
