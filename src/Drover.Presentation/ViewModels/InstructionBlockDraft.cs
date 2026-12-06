namespace Drover.Presentation.ViewModels;

/// <summary>One named block of a space's instructions, as the screen edits it before it is saved.</summary>
public sealed class InstructionBlockDraft
{
    #region Properties

    /// <summary>Null for a block that is not saved yet.</summary>
    public Guid? Id { get; init; }

    public string Name { get; set; } = string.Empty;

    public string Text { get; set; } = string.Empty;

    public bool Enabled { get; set; } = true;

    /// <summary>A key that stays the same while the block moves, for a view that keeps one row per block.</summary>
    public Guid Key { get; } = Guid.NewGuid();

    #endregion

    #region Public Methods

    public static InstructionBlockDraft From(SpaceInstructionBlock block) =>
        new() { Id = block.Id, Name = block.Name, Text = block.Text, Enabled = block.Enabled };

    public SpaceInstructionBlock ToBlock() => new(Id, Name, Text, Enabled);

    #endregion
}
