namespace Drover.Domain.Agents;

/// <summary>The capabilities a registered runtime has proved against the runtime conformance suite.</summary>
public sealed record AgentRuntimeDescriptor(
    string Kind,
    string DisplayName,
    IReadOnlyList<string> Capabilities,
    IReadOnlyList<string> BuiltInTools,
    bool NeedsSandbox)
{
    #region Constants

    public const string DefaultKind = "built_in";

    #endregion
}
