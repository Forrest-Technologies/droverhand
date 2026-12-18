namespace Drover.Presentation.ViewModels;

/// <summary>
/// The bots of the space. Its job: pick a bot to change, make a new one, or bring one in from a file.
/// </summary>
public sealed partial class BotListViewModel(
    DroverApi api,
    SessionState session,
    Navigator navigator,
    ToastService toasts,
    ILogger<BotListViewModel> logger) : ObservableObject, IImportFlow
{
    #region Private Fields

    private static readonly ImportWords words = new("Import a bot", "Bot file", "This file is larger than a bot file can be (256 KB).");

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State), nameof(Crew), nameof(ShowsNewBot), nameof(ShowsAddUnder))]
    private IReadOnlyList<BotSummary>? bots;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State), nameof(ShowsNewBot), nameof(ShowsAddUnder), nameof(ShowsImport))]
    private IReadOnlyList<ModelConnectionSummary>? connections;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ImportTitle), nameof(CanImport), nameof(Reviewed))]
    private BotImportPreview? preview;

    [ObservableProperty]
    private bool importing;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ReadLabel), nameof(ImportLabel))]
    private bool importBusy;

    [ObservableProperty]
    private string? importProblem;

    [ObservableProperty]
    private ImportFileViewModel form = new(logger, words);

    private string? fileText;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    private string? loadProblem;

    #endregion

    #region Properties

    public static string Title => "Crew · DroverHand";

    public static string Heading => "Crew";

    public static string LoadFailedTitle => "DroverHand could not load the bots";

    public static string TryAgain => "Try again";

    public static string Loading => "Loading the bots.";

    public static string NoModelTitle => "No model is connected";

    public static string NoModelCause => "A bot needs a model, and this space has none yet.";

    public static string NoModelAction => "Connect a model";

    public static string NoModelAddress => Addresses.SetupModel;

    public static string NoBotTitle => "No bot yet";

    public static string NoBotCause => "Make your first bot, then choose its model, instructions, and tools.";

    public static string NoBotForMember => "This space has no bots yet. An owner or admin of the space can create one.";

    public static string MemberHint => "Owners and admins of this space change its bots. You can see them and talk to them.";

    public static string ListName => "Bots";

    public static string PausedBadge => "Paused";

    /// <summary>Which of the screen's states it is in, in the order the web screen decides them.</summary>
    public BotListState State => (LoadProblem, Bots, Connections) switch
    {
        ({ }, _, _) => BotListState.Failed,
        (_, null, _) or (_, _, null) => BotListState.Loading,
        (_, _, { Count: 0 }) => BotListState.NoModel,
        (_, { Count: 0 }, _) when CanEdit => BotListState.NoBot,
        (_, { Count: 0 }, _) => BotListState.NoBotForMember,
        _ => BotListState.Listed,
    };

    // The server decides this for every request. Here it only keeps controls a person cannot use off the screen.
    public bool CanEdit => session.Space?.Role is "owner" or "admin";

    /// <summary>The header's button, shown when there is a bot already and a model to make another with.</summary>
    public bool ShowsNewBot => CanEdit && Bots is { Count: > 0 } && Connections is { Count: > 0 };

    /// <summary>Each row's button that makes a bot under it.</summary>
    public bool ShowsAddUnder => CanEdit && Connections is { Count: > 0 };

    public static string NewBotLabel => "New bot";

    public static string ImportBotLabel => "Import a bot";

    /// <summary>The header's import button: a bot from a file needs a model to think with, as any new bot does.</summary>
    public bool ShowsImport => CanEdit && Connections is { Count: > 0 };

    public object? Reviewed => Preview;

    public string ImportTitle => Preview is null ? Form.Title : $"Review {Preview.Name}";

    public string ReadLabel => ImportBusy ? "Reading the file" : "Read the file";

    public string ImportLabel => ImportBusy ? "Importing" : "Import, paused";

    /// <summary>A bot whose file was read, and which has a model to think with, can be imported.</summary>
    public bool CanImport => Preview is { Model: not null };

    public static string MakeBotLabel => "Make a bot";

    /// <summary>The bots as the crew they form: a bot, then the bots it manages, set in beneath it.</summary>
    public IReadOnlyList<CrewNode> Crew => Bots is null ? [] : CrewTree.From(Bots);

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    #endregion

    #region Public Methods

    /// <summary>Runs when the screen opens: the bots are read once it is known who is signed in.</summary>
    public async Task Open()
    {
        if (await session.Load() is not null)
        {
            await Load();
        }
    }

    [RelayCommand]
    public async Task Load()
    {
        LoadProblem = null;

        try
        {
            Connections = await api.ListModelConnections(SpaceId);
            Bots = await api.ListBots(SpaceId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(BotListViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    /// <summary>
    /// Opens the editor on a bot that is not made yet, at the top of the crew or under <paramref name="parentBotId"/>.
    /// Nothing is stored until the person saves it there.
    /// </summary>
    [RelayCommand]
    public void Create(Guid? parentBotId) => navigator.NavigateTo(Addresses.NewBot(parentBotId));

    [RelayCommand]
    public void StartImporting()
    {
        Form = new(logger, words);
        (Preview, fileText, ImportProblem) = (null, null, null);
        Importing = true;
    }

    [RelayCommand]
    public void StopImporting() => Importing = false;

    /// <summary>Asks the server what bot the file holds. Nothing is added by reading it.</summary>
    [RelayCommand]
    public Task ReadForm() =>
        WhileImporting(async () =>
        {
            Preview = null;
            fileText = Form.Text;
            Preview = await api.PreviewBotImport(SpaceId, fileText);
        });

    /// <summary>Adds the bot, paused, and opens its settings: that is where it is set up and turned on.</summary>
    [RelayCommand]
    public Task Import() =>
        WhileImporting(async () =>
        {
            var added = await api.ImportBot(SpaceId, fileText!);
            Importing = false;
            toasts.Show(BotFileWords.Imported(added), ToastKind.Success);
            navigator.NavigateTo(Addresses.Bot(added.Id));
        });

    /// <summary>Only editors see Purpose. Never derive a description from instructions.</summary>
    public (string Handle, string? Role, string? Maker) Facts(BotSummary bot)
    {
        var maker = bot.MadeByBotId is { } id ? Bots?.FirstOrDefault(candidate => candidate.Id == id) : null;
        var role = CanEdit ? bot.Purpose?.Trim() : null;
        if (string.IsNullOrEmpty(role))
        {
            var lead = bot.ParentBotId is { } parent ? Bots?.FirstOrDefault(candidate => candidate.Id == parent) : null;
            role = lead is null ? null : $"Reports to @{lead.Handle}";
        }

        return ($"@{bot.Handle}", role, maker is null ? null : $"Made by {maker.Name}");
    }

    public static string AddUnderLabel(BotSummary bot) => $"New bot under {bot.Name}";

    public static string BeneathName(BotSummary bot) => $"Bots under {bot.Name}";

    /// <summary>Keep each matching bot under its managers, even when only its handle matched.</summary>
    public IReadOnlyList<CrewNode> FindCrew(string query)
    {
        if (query.Length == 0)
        {
            return Crew;
        }

        IReadOnlyList<CrewNode> Matches(IReadOnlyList<CrewNode> nodes) =>
            [.. nodes.Select(node => node with { Children = Matches(node.Children) })
                .Where(node => node.Children.Count > 0
                    || node.Bot.Name.Contains(query, StringComparison.CurrentCultureIgnoreCase)
                    || node.Bot.Handle.Contains(query, StringComparison.OrdinalIgnoreCase))];

        return Matches(Crew);
    }

    public static int Hue(BotSummary bot) => BotIdentity.Hue(bot.Id);

    public string? PictureOf(BotSummary bot) =>
        bot.Avatar?.FileId is { } fileId ? api.FileAddress(SpaceId, fileId) : null;

    public string? SheetAddressOf(BotSummary bot) =>
        bot.Avatar?.SheetFileId is { } sheet ? api.FileAddress(SpaceId, sheet) : null;

    public SpriteSheetBody? SheetOf(BotSummary bot) => bot.Avatar?.Sheet;

    #endregion

    #region Private Methods

    private async Task WhileImporting(Func<Task> work)
    {
        ImportBusy = true;
        ImportProblem = null;

        try
        {
            await work();
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(BotListViewModel));
            ImportProblem = Failures.Sentence(exception, "Check that the server is running.");
        }
        finally
        {
            ImportBusy = false;
        }
    }

    #endregion
}
