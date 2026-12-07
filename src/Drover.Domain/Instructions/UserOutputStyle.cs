namespace Drover.Domain.Instructions;

/// <summary>
/// The style one person asks every bot that answers them to write in, in every space: length, tone, formatting,
/// language. It is added after every other instruction a bot is given, and it is instructions to the model only.
/// A person with no row has no style of their own.
/// </summary>
public sealed class UserOutputStyle : IUserOwned
{
    #region Private Fields

    public const int MaxTextLength = FieldLimits.OutputStyle;

    #endregion

    #region Properties

    public Guid UserId { get; set; }

    public required string Text { get; set; }

    public DateTimeOffset UpdatedAt { get; set; }

    #endregion
}
