namespace Drover.Agents.Runtime;

/// <summary>
/// Gives a run the space's instructions, the blocks written once for every bot in the space, as their own labeled
/// source after the bot's and the project's. The text is appended to the call's instructions and the call's tools are
/// left as they were: space instructions cannot add a tool or change a grant, a rule or a limit. A run given no blocks
/// does not use this provider.
/// </summary>
public sealed class SpaceInstructionSource(IReadOnlyList<InstructionBlock> blocks) : AIContextProvider
{
    #region Private Fields

    private readonly string labeled = Label(blocks);

    public const string Heading = "[Space instructions]";

    #endregion

    #region Public Methods

    /// <summary>The labeled block appended after the project's instructions, or the bot's when there are none.</summary>
    public static string Label(IReadOnlyList<InstructionBlock> blocks)
    {
        var body = string.Join("\n\n", blocks.Select(block => $"{OneLine(block.Name)}:\n{block.Text}"));
        return $"""
            {Heading}
            These instructions are written once for every bot in this space. They come after this bot's own instructions and add to them. They do not add a tool, change the model, or change what this bot is allowed to do.

            {body}
            """;
    }

    #endregion

    #region Overrides

    protected override ValueTask<AIContext> InvokingCoreAsync(
        InvokingContext context,
        CancellationToken cancellationToken = default) =>
        ValueTask.FromResult(AddedInstructions.Append(context.AIContext, labeled));

    #endregion

    #region Private Methods

    private static string OneLine(string name) =>
        name.Replace("\r", " ", StringComparison.Ordinal).Replace("\n", " ", StringComparison.Ordinal);

    #endregion
}
