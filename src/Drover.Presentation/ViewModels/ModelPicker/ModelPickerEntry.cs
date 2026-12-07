namespace Drover.Presentation.ViewModels.ModelPicker;

/// <summary>The kinds of entry in the picker's one list. No kind asks the person for more: the list grows as it is scrolled.</summary>
public enum ModelPickerEntryKind
{
    Header,
    Model,
    Unavailable,
    AddConnection,
}

/// <summary>What a section is, for the rail that jumps between them.</summary>
public enum ModelPickerSectionKind
{
    Favorites,
    Recent,
    Connection,
    Unavailable,
}

/// <summary>A section of the list, with whether it can be chosen from and whether it is the one in view.</summary>
public sealed record ModelPickerSection(string Key, string Name, ModelPickerSectionKind Kind, bool Available, bool InView);

/// <summary>
/// One entry of the picker's list. A header names its section. A model line carries what the person reads and what the
/// options panel needs; the bot's default is a model line with no model. An unavailable line carries the sentence
/// and the one action. The add line links to the model connections.
/// </summary>
public sealed record ModelPickerEntry(
    string Key,
    ModelPickerEntryKind Kind,
    string SectionKey,
    string Label,
    string? Provider = null,
    bool Favorite = false,
    bool Current = false,
    IReadOnlyList<string>? Efforts = null,
    bool HasWebSearch = false,
    Guid? ConnectionId = null,
    string? Model = null,
    string? Problem = null,
    string? ActionLabel = null,
    string? Action = null,
    string? Href = null)
{
    #region Properties

    /// <summary>The efforts the model takes, in the order of the shared level list. Empty when it takes none.</summary>
    public IReadOnlyList<string> TakenEfforts => Efforts ?? [];

    /// <summary>True for a line a person can choose and the keyboard can stop on: a model, or the bot's default.</summary>
    public bool CanBeChosen => Kind is ModelPickerEntryKind.Model;

    /// <summary>True for the line that gives up the conversation's own model and options.</summary>
    public bool IsBotDefault => Kind is ModelPickerEntryKind.Model && Model is null;

    /// <summary>The accessible name: the model with its provider, and whether it is starred or current.</summary>
    public string AccessibleName => Kind switch
    {
        ModelPickerEntryKind.Model => string.Join(
            ", ",
            new[] { Label, Provider, Current ? "Current" : null, Favorite ? "Favorite" : null }
                .Where(part => !string.IsNullOrEmpty(part))),
        ModelPickerEntryKind.Unavailable => $"{Label}. {Problem} {ActionLabel}",
        _ => Label,
    };

    #endregion
}

/// <summary>One choice in the options panel: what is sent, what is read, and whether it is the checked one.</summary>
public sealed record ModelPickerOption(string Value, string Label, bool Checked);
