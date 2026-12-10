namespace Drover.Engine.Tools;

/// <summary>
/// A tool the server itself implements. Each one is a row in every space's catalog, so it is off until granted and
/// obeys the grant rules like any other tool. <see cref="Name"/> is the catalog name; the model sees it with dots
/// replaced, because model providers do not accept a dot in a function name. A failure the model should read is a
/// <see cref="BuiltinToolException"/>; any other exception reaches the model as "the tool failed" and is logged.
/// </summary>
public sealed record BuiltinTool(
    string Name,
    string Title,
    string Description,
    JsonElement InputSchema,
    ToolSensitivity Sensitivity,
    Func<BuiltinToolCall, CancellationToken, Task<JsonElement>> Run)
{
    #region Properties

    /// <summary>
    /// Reserved for private secret entry, screen takeover, and approval to save a bot. These tools wait for a person
    /// before every use, on every server, whatever their grant says: the tool gate treats
    /// allow as ask, when the agent is built and again when the call is made. A property of the tool, not of a grant,
    /// so no grant, editor, or client can take it away.
    /// </summary>
    public bool AlwaysAsks { get; init; }

    /// <summary>
    /// A call that <see cref="RequiresApprovalForCall"/> holds waits for a person, as an <see cref="AlwaysAsks"/> call
    /// does, even where the run could not otherwise ask anyone. The grant still decides first: a call whose grant, read
    /// through the approval level, is not allow is refused before any card. Set by the <c>local.*</c> tools, which ask
    /// once per conversation before a bot works on a person's own computer.
    /// </summary>
    public bool HoldsForAPerson { get; init; }

    /// <summary>
    /// Whether a call on this tool granted Ask still needs a person when the approval level asks only before risky
    /// actions. Every built-in tool states one: <c>BuiltinToolRiskTests</c> fails for a tool left at
    /// <see cref="ToolRisk.Unstated"/>, which the gate treats as risky.
    /// </summary>
    public ToolRisk Risk { get; init; }

    /// <summary>
    /// Running a call twice has the same effect as running it once, so a call cut off by a restart may run again,
    /// though the tool changes something. A call a person approved runs again without asking again.
    /// </summary>
    public bool IsIdempotent { get; init; }

    /// <summary>
    /// What a person asked to approve a call should also see that the call's arguments do not say, read on the server
    /// when the call starts to wait. It must only read. Null for a tool that adds nothing.
    /// </summary>
    public Func<BuiltinToolCall, CancellationToken, Task<IReadOnlyList<ToolApprovalDetail>>>? DescribeForApproval { get; init; }

    /// <summary>
    /// Resolves the exact arguments a person is approving, so changing server state after a yes cannot change the
    /// call. The row is updated with these arguments before the approval event is written.
    /// </summary>
    public Func<BuiltinToolCall, CancellationToken, Task<ToolApprovalPreparation>>? PrepareApproval { get; init; }

    /// <summary>
    /// Why this call must be refused without asking a person, or null when a person may be asked. Asked while the
    /// call waits for approval, before any card: a call whose own rules refuse it has nothing to ask a person about.
    /// Returns the sentence the model is given as the call's result. Must only read and is called outside a tenant scope.
    /// </summary>
    public Func<BuiltinToolCall, CancellationToken, Task<string?>>? RefuseBeforeAsking { get; init; }

    /// <summary>
    /// Optional per-call check that returns true when this specific call must wait for a person's approval even when
    /// the tool's grant is allow. Must only read. Null when the grant and <see cref="AlwaysAsks"/> decide alone.
    /// </summary>
    public Func<BuiltinToolCall, CancellationToken, Task<bool>>? RequiresApprovalForCall { get; init; }

    /// <summary>A hash of what the model is told about the tool. A change to it is a change to the definition.</summary>
    public string DefinitionHash { get; } = Convert.ToHexString(
        SHA256.HashData(Encoding.UTF8.GetBytes($"{Name}\n{Description}\n{InputSchema.GetRawText()}")));

    #endregion

    #region Public Methods

    /// <summary>The name the model calls a catalog tool by. Tool server names contain a double underscore; these never do.</summary>
    public static string ModelName(string catalogName) => catalogName.Replace('.', '_');

    #endregion
}


/// <summary>The exact arguments stored with an approval, and what a person sees beside them.</summary>
public sealed record ToolApprovalPreparation(
    JsonElement Arguments,
    IReadOnlyList<ToolApprovalDetail> Details);
