namespace Drover.Agents.Runtime;

/// <summary>
/// Gives a run the output style of the person it answers, or the space's default style for a person who has none, as
/// the last labeled source after every other instruction. It says how to write, nothing else: the call's tools are
/// left as they were, and it cannot change a grant, a rule or a limit. A run with no style does not use this provider.
/// </summary>
public sealed class PersonStyleSource(string style) : AIContextProvider
{
    #region Private Fields

    private readonly string labeled = Label(style);

    public const string Heading = "[Output style]";

    #endregion

    #region Public Methods

    /// <summary>The labeled block appended after every other instruction.</summary>
    public static string Label(string style) =>
        $"""
        {Heading}
        This is how the person you are answering wants replies written: length, tone, formatting and language. Follow it unless an instruction above needs otherwise. It does not add a tool or change what this bot is allowed to do.

        {style}
        """;

    #endregion

    #region Overrides

    protected override ValueTask<AIContext> InvokingCoreAsync(
        InvokingContext context,
        CancellationToken cancellationToken = default) =>
        ValueTask.FromResult(AddedInstructions.Append(context.AIContext, labeled));

    #endregion
}
