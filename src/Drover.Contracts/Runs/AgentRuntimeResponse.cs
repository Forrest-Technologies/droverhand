namespace Drover.Contracts.Runs;

/// <summary>An agent runtime this deployment offers.</summary>
public sealed record AgentRuntimeResponse(
    string Kind,
    string DisplayName,
    IReadOnlyList<string> Capabilities,
    IReadOnlyList<string> BuiltInTools,
    bool NeedsSandbox);
