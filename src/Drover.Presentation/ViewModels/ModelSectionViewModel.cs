namespace Drover.Presentation.ViewModels;

/// <summary>The Model section of the bot editor: which model the bot thinks with, and only the settings that model has.</summary>
public sealed class ModelSectionViewModel
{
    #region Private Fields

    private readonly BotEditorViewModel editor;

    private static readonly SegmentOption<string>[] webSearch = [new("off", "Off"), new("automatic", "When needed"), new("on", "Always")];

    private bool enterModelId;

    #endregion

    #region Constructors

    public ModelSectionViewModel(BotEditorViewModel editor)
    {
        this.editor = editor;
        Picker.Chosen = ChooseFromPicker;
        Picker.SaveFavorite = editor.SaveModelFavorite;
        Picker.Notice = editor.Tell;
        Picker.Logger = editor.Log;
        Picker.OnRetry = LoadPicker;
    }

    #endregion

    #region Properties

    /// <summary>
    /// The model picker over every model of the space, with no default row and no recent list: the bot has no
    /// default to fall back to. It is empty until <see cref="LoadPicker"/> reads the models.
    /// </summary>
    public ModelPickerViewModel Picker { get; } = new();

    public static string ConnectionLabel => "Connection";

    public static string ModelLabel => "Model";

    public static string ModelNameLabel => "Model name";

    public static string LoadingModels => "Loading the models of this connection.";

    public static string ManageConnections => "Manage model connections";

    public static string ManageConnectionsAddress => Addresses.Models;

    public static string UnknownModel => "DroverHand does not know this model's capabilities. Only settings shared by every model are shown.";

    public static string ReadersNotKnown => "The models that can read the screen are not known yet.";

    public static string NoReaders =>
        "This model cannot see images, and no model of this space is listed as reading them, so no other model can read the screen for this bot.";

    public static string ReaderLabel => "Reads the screen for this bot";

    public static string NeedsScreen => "This setting applies when the bot has a screen. Turn on Desktop in the Sandbox section first.";

    public static string OpenSandbox => "Open the Sandbox section";

    public static string ReasoningLabel => "Reasoning effort";

    public static string WebSearchLabel => "Built-in web search";

    public static IReadOnlyList<SegmentOption<string>> WebSearchOptions => webSearch;

    public static string StructuredOutputLabel => "Answer as a JSON object";

    public static string TemperatureLabel => "Temperature";

    public static string TemperatureHint => "0 is steady, 2 is loose.";

    public static string MaxOutputLabel => "Longest answer, in tokens";

    public static string LeftToModel => "Left to the model";

    public IReadOnlyList<ChoiceOption> ConnectionOptions =>
        [.. editor.Connections.Select(connection => new ChoiceOption(connection.Id.ToString(), connection.Name))];

    public string ConnectionValue => Draft.ModelConnectionId.ToString();

    /// <summary>True while the models of the chosen connection are being read.</summary>
    public bool LoadingShown => editor.Models is null;

    /// <summary>The model is chosen from the catalog, or else typed in a field.</summary>
    public bool ModelChosenFromList => Choices.Count > 0 && !enterModelId;

    public IReadOnlyList<ChoiceOption> ModelOptions =>
    [
        .. Choices.Any(entry => entry.Model == Draft.Model) ? [] : (ChoiceOption[])[new(Draft.Model, Draft.Model)],
        .. Choices.Select(entry => new ChoiceOption(entry.Model, entry.DisplayName)),
    ];

    public string ModelFieldHint =>
        enterModelId ? "Enter the model ID your provider expects." : "This connection does not list its models. Type the name it expects.";

    public bool EntryToggleShown => editor.Models is not null && Choices.Count > 0;

    public string EntryToggleLabel => enterModelId ? "Choose from the catalog" : "Enter a model ID";

    public bool UnknownModelShown => Known is null && editor.Models is not null;

    // Offered wherever it can matter: a reader is set, or the model cannot see and there is a model that can, or the
    // bot has a screen it cannot see. A bot that sees for itself and has none set is not asked.
    public bool ReaderShown =>
        Draft.ScreenReader is not null
        || (editor.ModelSeesImages is false && (Draft.Desktop || editor.Readers is { Count: > 0 }));

    /// <summary>Which of the three things the reader part shows, while it is shown.</summary>
    public ReaderShows ReaderShows => editor.Readers switch
    {
        null => ReaderShows.NotKnown,
        { Count: 0 } when Draft.ScreenReader is null => ReaderShows.NoneToChoose,
        _ => ReaderShows.Choice,
    };

    public IReadOnlyList<ChoiceOption> ReaderOptions =>
    [
        new(string.Empty, OwnModel),
        .. Draft.ScreenReader is { } stored && Chosen is null
            ? (ChoiceOption[])[new(ScreenReaderChoice.ValueOf(stored.ModelConnectionId, stored.Model), stored.Model)]
            : [],
        .. (editor.Readers ?? []).Select(reader => new ChoiceOption(reader.Value, reader.DisplayName, reader.ConnectionName)),
    ];

    public string ReaderValue => Draft.ScreenReader is { } reader ? ScreenReaderChoice.ValueOf(reader.ModelConnectionId, reader.Model) : string.Empty;

    public string ReaderHint => Draft.ScreenReader is null
        ? "This model cannot see images. Choose a model that can describe each screenshot and tell the bot where to click."
        : $"The bot gets a written description of each screenshot. This is slower and less precise than using a model that can see images. Each screenshot also makes a call to {Chosen?.DisplayName ?? Draft.ScreenReader.Model}.";

    public bool NeedsScreenShown => !Draft.Desktop;

    /// <summary>The efforts the model offers, with the choice of leaving it to the model first, or null when it offers none.</summary>
    public IReadOnlyList<ChoiceOption>? ReasoningOptions => Known is { ReasoningEfforts.Count: > 0 } reasoning
        ? [new(string.Empty, LeftToModel), .. reasoning.ReasoningEfforts.Select(effort => new ChoiceOption(effort, effort))]
        : null;

    public bool WebSearchShown => Known is { WebSearch: true };

    public bool StructuredOutputShown => Known is { StructuredOutput: true };

    public string? MaxOutputHint => Known?.MaxOutputSize is { } most ? $"This model writes at most {most}." : null;

    public ModelCapabilitiesResponse? Known => editor.Models?.FirstOrDefault(entry => entry.Model == Draft.Model)?.Capabilities;

    private BotDraft Draft => editor.Draft!;

    private IReadOnlyList<ModelCatalogResponse> Choices =>
        [.. (editor.Models ?? []).Where(ConnectionChoice.IsChatModel).OrderBy(entry => entry.DisplayName, StringComparer.OrdinalIgnoreCase)];

    private ScreenReaderChoice? Chosen =>
        Draft.ScreenReader is { } reader
            ? editor.Readers?.FirstOrDefault(choice => choice.ConnectionId == reader.ModelConnectionId && choice.Model == reader.Model)
            : null;

    private string OwnModel => editor.ModelSeesImages is false ? "Its own model (cannot read images)" : "Its own model";

    #endregion

    #region Public Methods

    public async Task ChooseConnection(string id)
    {
        if (Guid.TryParse(id, out var connectionId) && connectionId != Draft.ModelConnectionId)
        {
            enterModelId = false;
            Draft.ModelConnectionId = connectionId;
            await editor.ChooseConnection(connectionId);
            ShowDraftInPicker();
        }
    }

    public void ChooseModel(string model)
    {
        Draft.Model = model;
        Draft.KeepWhatModelSupports(Known);
        editor.Changed();
        ShowDraftInPicker();
    }

    /// <summary>
    /// Reads the models of every connection of the space for the picker. A failure is not the editor's: the picker
    /// says it could not load them, with the way to try again, and the Model section keeps working.
    /// </summary>
    public async Task LoadPicker()
    {
        if (editor.Draft is null)
        {
            return;
        }

        Picker.ShowLoading();
        try
        {
            var choices = await editor.ReadSpaceModels();
            Picker.Offer(new(
                choices.Models,
                choices.Unavailable,
                CurrentChoice(),
                CanAddConnections: editor.CanAddModelConnections));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            editor.Log.LogWarning(exception, "The models of the space could not be read for the picker of the {Screen} screen", nameof(BotEditorViewModel));
            Picker.ShowFailed();
        }
    }

    /// <summary>
    /// The picker chose a model: the connection, the model, the effort and the web search all go into the draft in
    /// one step, and the connection's catalog is read for the other capability checks. The model is kept: the
    /// connection's default never replaces it.
    /// </summary>
    public async Task ChooseFromPicker(ModelPickerChoice choice)
    {
        if (choice.ConnectionId is not { } connectionId || choice.Model is not { } model)
        {
            return;
        }

        var reload = connectionId != Draft.ModelConnectionId;
        enterModelId = false;
        Draft.ModelConnectionId = connectionId;
        Draft.Model = model;
        Draft.ReasoningEffort = choice.ReasoningEffort ?? string.Empty;
        Draft.WebSearch = choice.WebSearch ?? "off";
        editor.Changed();
        await editor.ShowCatalogOf(connectionId, reload);
        ShowDraftInPicker();
    }

    public void ChooseReader(string value)
    {
        Draft.ScreenReader = ScreenReaderChoice.Read(value);
        editor.Changed();
    }

    /// <summary>The section was closed: it opens on the catalog again, as on the web.</summary>
    public void Reset() => enterModelId = false;

    public void ToggleModelEntry()
    {
        enterModelId = !enterModelId;
        editor.Notify();
    }

    #endregion

    #region Private Methods

    private ModelPickerChoice CurrentChoice() => new(Draft.ModelConnectionId, Draft.Model, Draft.ReasoningEffort, Draft.WebSearch);

    // The picker shows what the draft says, whichever control last changed it.
    private void ShowDraftInPicker() => Picker.UpdateCurrent(CurrentChoice());

    #endregion
}
