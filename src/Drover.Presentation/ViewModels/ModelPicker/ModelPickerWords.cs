namespace Drover.Presentation.ViewModels.ModelPicker;

/// <summary>The words the model picker uses for efforts and web search, so every screen that shows them says the same thing.</summary>
public static class ModelPickerWords
{
    #region Properties

    /// <summary>What an empty effort is called: the model's own default, with no effort sent.</summary>
    public const string ModelDefault = "Model's default";

    /// <summary>Off, when needed and always, the words the bot editor already uses.</summary>
    public static IReadOnlyList<SegmentOption<string>> WebSearch => ModelSectionViewModel.WebSearchOptions;

    #endregion

    #region Public Methods

    /// <summary>
    /// One effort level in words. A level the catalog reports that this list does not know is shown as itself, in
    /// sentence case.
    /// </summary>
    public static string Effort(string level) => level.ToLowerInvariant() switch
    {
        "" => ModelDefault,
        "minimal" => "Minimal",
        "low" => "Low",
        "medium" => "Medium",
        "high" => "High",
        "xhigh" => "Extra high",
        "max" => "Max",
        var unknown => $"{char.ToUpperInvariant(unknown[0])}{unknown[1..]}",
    };

    #endregion
}
