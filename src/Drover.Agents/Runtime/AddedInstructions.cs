namespace Drover.Agents.Runtime;

/// <summary>How a labeled instruction source adds its text to a model call: after what the call already has, with the same tools and messages.</summary>
internal static class AddedInstructions
{
    #region Public Methods

    public static AIContext Append(AIContext given, string labeled) => new()
    {
        Instructions = string.IsNullOrEmpty(given.Instructions) ? labeled : $"{given.Instructions}\n\n{labeled}",
        Tools = given.Tools,
        Messages = given.Messages,
    };

    #endregion
}
