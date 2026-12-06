namespace Drover.Domain.Instructions;

/// <summary>
/// One named block of text a space adds to the instructions of every bot in it, after the bot's own and its
/// project's. Blocks are read in <see cref="Position"/> order; one that is off is kept and given to no bot. The text is
/// instructions to the model only: it grants no tool and changes no rule or limit. Every member reads the blocks;
/// owners and admins change them.
/// </summary>
public sealed class SpaceInstruction : ISpaceOwned
{
    #region Private Fields

    public const int MaxNameLength = FieldLimits.InstructionBlockName;

    public const int MaxTextLength = FieldLimits.InstructionBlock;

    #endregion

    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public required string Name { get; set; }

    public string Text { get; set; } = string.Empty;

    public int Position { get; set; }

    public bool Enabled { get; set; } = true;

    public DateTimeOffset CreatedAt { get; set; }

    public DateTimeOffset UpdatedAt { get; set; }

    #endregion
}
