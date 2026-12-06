namespace Drover.Contracts.Instructions;

/// <summary>
/// One named block of a space's instructions. A block that is off is kept and given to no bot. <see cref="Id"/> is
/// null in a request for a block that is new.
/// </summary>
public sealed record SpaceInstructionBlock(Guid? Id, string Name, string Text, bool Enabled = true);

/// <summary>
/// What a space adds to every bot's instructions, in order, and the style given to members who have chosen none.
/// Every member reads it; owners and admins change it.
/// </summary>
public sealed record SpaceInstructionsResponse(IReadOnlyList<SpaceInstructionBlock> Blocks, string DefaultStyle);

/// <summary>
/// The whole set of a space's blocks, in the order bots read them, and the default style. A block left out of
/// <see cref="Blocks"/> is removed. A part left null keeps its stored value.
/// </summary>
public sealed record SetSpaceInstructionsRequest(IReadOnlyList<SpaceInstructionBlock>? Blocks, string? DefaultStyle = null);

/// <summary>
/// The style a person asks every bot that answers them to write in, in any space. Empty text means none: the space's
/// default applies, if it has one.
/// </summary>
public sealed record OutputStyleSetting(string Text);

/// <summary>A starting point for a person's style. Picking one copies its text into the editor, where it can be changed.</summary>
public sealed record OutputStylePreset(string Name, string Text);

/// <summary>The starting points the style editor offers. They are plain text, so nothing about them is hidden.</summary>
public static class OutputStylePresets
{
    #region Properties

    public static IReadOnlyList<OutputStylePreset> All { get; } =
    [
        new(
            "Brief",
            "Keep answers short. Lead with the answer, then only the detail that changes what I do next. No filler, no restating my question."),
        new(
            "Plain language",
            "Use plain, everyday words and short sentences. Explain any technical term the first time you use it."),
        new(
            "Step by step",
            "When I need to do something, give numbered steps, one action per step, in the order I do them. Say what I should see after each step."),
    ];

    #endregion
}
