namespace Drover.Presentation.ViewModels;

/// <summary>
/// One paired computer as the Computers screen shows it: its name, whether it is connected or when it was last seen,
/// its offered folders in full (a phone offers at most one, and with none it says nothing about folders), any per-computer allowances
/// reported by the connector, whether it offers its screen to bots, which bots may use it, and the accessible names of
/// its actions.
/// </summary>
public sealed record ComputerRow(
    Guid Id,
    string Name,
    string Platform,
    string? Version,
    IReadOnlyList<string> Folders,
    bool Connected,
    string StatusText,
    bool AllowRoutines,
    bool AllowShared,
    IReadOnlyList<string> Allowances,
    string RemoveLabel,
    bool OffersFolders = true,
    string? ScreenWords = null,
    bool OnlyChosenBots = false,
    IReadOnlyList<ConnectorBotItem>? ChosenBots = null,
    string BotsWords = ComputersViewModel.AllBotsWords,
    string ChooseBotsLabel = ComputersViewModel.ChooseBotsWords);


/// <summary>One bot in the sheet that chooses which bots may use a computer, and whether it is ticked.</summary>
public sealed record BotChoiceRow(Guid Id, string Name, bool Chosen);


/// <summary>
/// One switch under "Advanced" on this computer's screen: what turning it on lets bots do, and in one line what that
/// risks.
/// </summary>
public sealed record ScreenFreedomRow(ScreenFreedom Freedom, string Label, string Risk, bool On);


/// <summary>What the screen part of this computer's card is showing. One at a time, the most pressing first.</summary>
public enum ScreenCardState
{
    /// <summary>Nothing about the screen is shown: not a desktop, not paired in this space, or a build without it.</summary>
    Hidden,
    Off,
    On,
    MissingPermission,
    RestartNeeded,
    UnsignedBuild,
    DesktopNotSupported,
    NoDesktopSession,
    ProtectedFolder,
    InUse,
    Paused,
}


/// <summary>
/// The signed-in person's own computers in this space. Its job: see which of your computers a bot can work on, and
/// add or remove one. The pairing command is built from the origin this client is signed in to; the server never
/// returns a command string. Per-computer switches (routines, shared conversations) are reported read-only here and
/// can only be changed on the computer itself. On a desktop, <see cref="IThisComputer"/> adds this computer: one
/// button picks a folder and pairs it with no code, and its two switches are set here because this is that computer.
/// The same card holds this computer's screen. That part's job: turn your computer's screen on for bots, see when a
/// bot is using it, and stop it. It renders what <see cref="IThisComputer.Screen"/> reports and sends the person's
/// intent back; what a bot may do on the screen is decided by the connector on this computer and by the server.
/// What stands between the switch and a working screen is the check panel (<see cref="ScreenCheckPanel"/>): while a
/// line of it has not passed, the system is asked again every second, so a line turns to passed without a press.
/// Every computer, this one too, says which bots may use it; "Choose bots" opens a sheet with one switch (every bot, or
/// only those ticked) and the space's bots to tick, and sends nothing until Save. The server enforces the choice.
/// </summary>
public sealed partial class ComputersViewModel(
    DroverApi api,
    SessionState session,
    TimeProvider time,
    ILogger<ComputersViewModel> logger,
    IThisComputer? thisComputer = null) : ObservableObject
{
    #region Private Fields

    private Guid? reloadedFor;

    private Task reloading = Task.CompletedTask;

    private bool listening;

    private int loadGeneration;

    private int pairingGeneration;

    private CancellationTokenSource? pairingWatch;

    private string? pairingCode;

    private DateTimeOffset? pairingExpiresAt;

    private bool pairingExpired;

    private CancellationTokenSource? screenWatch;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State), nameof(IsEmpty))]
    private bool loaded;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    private string? loadProblem;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsEmpty), nameof(OtherComputers), nameof(ThisComputerStatus), nameof(ThisComputerRow), nameof(BotsComputerName), nameof(BotsSheetTitleWords))]
    private IReadOnlyList<ComputerRow> computers = [];

    [ObservableProperty]
    private string? actionProblem;

    [ObservableProperty]
    private Guid? removingId;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(PairingCommand), nameof(PairingExpired))]
    private bool pairingOpen;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(PairingCommand), nameof(PairingExpired))]
    private bool pairingLoading;

    [ObservableProperty]
    private string? pairingProblem;

    // The bots sheet edits a draft; nothing reaches the server until Save.
    private readonly HashSet<Guid> chosenDraft = [];

    private int botsGeneration;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(BotsOpen), nameof(BotsComputerName), nameof(BotsSheetTitleWords), nameof(BotsLoading))]
    private Guid? botsFor;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(BotsSentence))]
    private bool onlyChosenDraft;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(BotsLoading), nameof(BotChoices), nameof(NoBots), nameof(CanSaveBots), nameof(BotsLoadFailed))]
    private IReadOnlyList<BotSummary>? spaceBots;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(BotChoices))]
    private string botQuery = string.Empty;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(BotsLoading), nameof(BotsLoadFailed))]
    private string? botsProblem;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(CanSaveBots))]
    private bool botsSaving;

    #endregion

    #region Constants

    public const string ScreenTitle = "Computers";

    public const string Job = "See which of your computers a bot can work on, and add or remove one.";

    public const string EmptySentence = "No computers yet. Add one to let a bot work in a folder on it.";

    public const string AddComputerWords = "Add a computer";

    public const string LoadingWords = "Loading your computers.";

    public const string LoadFailedSentence = "Drover could not load your computers.";

    public const string TryAgainWords = "Try again";

    public const string PairingSheetTitle = "Add a computer";

    public const string PairingLoadingWords = "Getting a pairing code.";

    public const string CommandLabel = "Pairing command";

    public const string CopyCommandLabel = "Copy the command";

    public const string PairingInstructions =
        "Run this on that computer, in the folder to share. The code works once, for 10 minutes.";

    public const string PairingPrivacyNotice =
        "What a bot reads or prints there is sent to this server and to the bot's model.";

    public const string PairingExpiredSentence =
        "That code has run out. Add the computer again for a new one.";

    public const string ConnectedWords = "Connected";

    public const string NotConnectedYetWords = "Not connected yet";

    public const string NoFoldersWords = "No folders shared yet.";

    public const string RoutinesAllowedWords = "Routines allowed";

    public const string SharedConversationsAllowedWords = "Shared conversations allowed";

    public const string RemoveWords = "Remove";

    public const string OffersScreenWords = "Offers its screen to bots.";

    public const string PausedOrOffWords = "Does not offer its screen right now.";

    /// <summary>
    /// What a person must still do once a computer offers its screen: no bot gets the screen tools on its own, so this
    /// says where they are turned on.
    /// </summary>
    public const string ScreenToolsSentence =
        "A bot can use it once its tools under \"Your computers\" are on. Open the bot, then Tools.";

    private const string BrowserGrantWords =
        "\"Use my browser\" set to Ask or Allow under Tools > Your computers";

    private const string PrivateBrowserChatWords = "Start in a private chat with the bot.";

    public const string BrowserToolsSentence =
        $"A bot also needs {BrowserGrantWords}. {PrivateBrowserChatWords}";

    public const string OpenBotsWords = "Open your bots";

    public const string BotsAddress = Addresses.Bots;

    public const string AllBotsWords = "Every bot can use it.";

    public const string NoChosenBotWords = "No bot can use it until you choose one.";

    public const string ChooseBotsWords = "Choose bots";

    public const string OnlyChosenSwitchWords = "Only bots I choose";

    public const string AllBotsSheetSentence =
        "Every bot can use this computer once its tools under \"Your computers\" are on. Turn this on to choose which.";

    public const string ChosenSheetSentence =
        "Only the bots you tick can use this computer. A bot that hands work to another does not pass its place on: tick each one.";

    public const string AllBrowserBotsSheetSentence =
        $"Every bot is eligible. Each also needs {BrowserGrantWords}. {PrivateBrowserChatWords}";

    public const string ChosenBrowserBotsSheetSentence =
        $"Only the bots you tick are eligible. Each also needs {BrowserGrantWords}. {PrivateBrowserChatWords}";

    public const string BotsLoadingWords = "Loading your bots.";

    public const string NoBotsWords = "You have no bots yet. Make one on the Bots screen, then choose it here.";

    public const string NoBotFoundWords = "No bot has that name.";

    public const string FindBotLabel = "Find a bot";

    public const string EarlierBotsWords = "Earlier bots";

    public const string MoreBotsWords = "More bots";

    public const string SaveBotsWords = "Save";

    public const string CancelBotsWords = "Cancel";

    public const string OtherEmptySentence = "No other computers yet. Add one to let a bot work in a folder on it.";

    public const string ThisComputerTitle = "This computer";

    public const string LetBotsWorkWords = "Let bots work on this computer";

    public const string ThisComputerOffSentence =
        "Pick a folder, and bots you allow in this space can work in it while this app is open.";

    public const string SettingUpWords = "Setting up this computer.";

    public const string AddFolderWords = "Add a folder";

    public const string RoutinesSwitchWords = "Routines can use this computer";

    public const string SharedSwitchWords = "Shared conversations can use this computer";

    public const string SwitchesSentence = "Only this computer can turn these on.";

    public const string StopSharingWords = "Stop letting bots work here";

    public const string ScreenSwitchWords = "Let bots use this screen";

    public const string ScreenSentence =
        "A bot you allow can see the apps on this screen and use them. What it sees goes to the bot's model.";

    public const string EscStopsSentence = "To stop it, press Esc, press Pause here, or click into the window it is using.";

    public const string PauseStopsSentence = "To stop it, press Pause here or click into the window it is using.";

    public const string ScreenStartingWords = "Getting this screen ready. The first time, Drover downloads its screen driver.";

    public const string TakeOverSwitchWords = "Let bots take over the screen";

    public const string TakeOverSentence =
        "A bot can then act in the foreground, moving the pointer, where it cannot act in the background.";

    public const string AlwaysAllowedTitle = "Apps bots may always use";

    public const string AdvancedTitle = "Advanced";

    public const string FreedomsSentence =
        "Each of these lets bots work faster and takes a safeguard away. They are set on this computer only: no bot and no server can change them. Password fields and Drover's own window always stay off limits.";

    public const string EveryLimitOnWords = "Every safeguard is on";

    public const string EveryAppWords = "Always allow every app";

    public const string EveryAppRisk = "Bots stop asking before they use an app, so a bot can act in any app that is open.";

    public const string GuardedAppsWords = "Let bots into password, banking, terminal and settings apps";

    public const string GuardedAppsRisk = "A bot can then see and change what those apps hold, and run commands in a terminal.";

    public const string AnyKeysWords = "Let bots press any key combination";

    public const string AnyKeysRisk = "A bot can then lock the screen, sign you out, open a place to run commands, or delete for good.";

    public const string AnyTextWords = "Let bots type any text";

    public const string AnyTextRisk = "A bot can then type a command that destroys data or runs a download.";

    public const string PausedWords = "Paused";

    public const string PauseWords = "Pause";

    public const string ResumeWords = "Resume";

    public const string PauseAccessibleName = "Pause bots on this screen";

    public const string ResumeAccessibleName = "Resume bots on this screen";

    /// <summary>How often the system is asked again while a line of the check panel has not passed.</summary>
    public static readonly TimeSpan ScreenCheckEvery = TimeSpan.FromSeconds(1);

    public const string UnsignedBuildSentence =
        "This is an unsigned build of Drover, and macOS will not keep the screen's permissions for it. Install a signed build to let bots use this screen.";

    public const string DesktopNotSupportedSentence = "Your desktop does not let apps control other windows yet.";

    public const string NoDesktopSessionSentence =
        "Drover is running where Windows shows no desktop, as a service does, so there is no screen for a bot to use. Open Drover from your own desktop.";

    public const string ProtectedFolderSentence =
        "Windows will not start Drover's screen driver from the folder this install keeps it in. Install Drover with its own installer to let bots use this screen.";

    #endregion

    #region Properties

    public ProjectScreenState State => (LoadProblem, Loaded) switch
    {
        ({ }, _) => ProjectScreenState.Failed,
        (_, false) => ProjectScreenState.Loading,
        _ => ProjectScreenState.Ready,
    };

    public bool IsEmpty => Loaded && LoadProblem is null && OtherComputers.Count == 0;

    /// <summary>True on a desktop, where this computer can be offered from the app itself.</summary>
    public bool OffersThisComputer => thisComputer is not null && session.Space is not null;

    public ThisComputerState ThisComputer =>
        thisComputer is not null && session.Space is { } space ? thisComputer.State(space.Id) : ThisComputerState.NotShared;

    /// <summary>The server's words for this computer, once its list names it.</summary>
    public string? ThisComputerStatus =>
        ThisComputer.ConnectorId is { } id ? Computers.FirstOrDefault(row => row.Id == id)?.StatusText : null;

    /// <summary>This computer's screen as its head reports it. Nothing on any other head.</summary>
    public ThisScreenState Screen => thisComputer?.Screen ?? ThisScreenState.None;

    /// <summary>
    /// What the screen part of the card shows. It is there only once this computer is paired in this space, because
    /// the screen is offered through that connector, and only in a build that can use the screen at all.
    /// </summary>
    public ScreenCardState ScreenState => (ThisComputer.Shared, Screen) switch
    {
        (false, _) or (_, { Readiness: ScreenReadiness.NotInThisBuild }) => ScreenCardState.Hidden,
        (_, { Readiness: ScreenReadiness.UnsignedBuild }) => ScreenCardState.UnsignedBuild,
        (_, { Readiness: ScreenReadiness.DesktopNotSupported }) => ScreenCardState.DesktopNotSupported,
        (_, { Readiness: ScreenReadiness.NoDesktopSession }) => ScreenCardState.NoDesktopSession,
        (_, { Readiness: ScreenReadiness.ProtectedFolder }) => ScreenCardState.ProtectedFolder,
        (_, { Allowed: false }) => ScreenCardState.Off,
        (_, { Readiness: ScreenReadiness.MissingPermission }) => ScreenCardState.MissingPermission,
        (_, { Readiness: ScreenReadiness.RestartNeeded }) => ScreenCardState.RestartNeeded,
        (_, { Paused: true }) => ScreenCardState.Paused,
        (_, { InUse: true }) => ScreenCardState.InUse,
        _ => ScreenCardState.On,
    };

    /// <summary>False where the switch could never work on this computer; the card then says why in its place.</summary>
    public bool CanAllowScreen =>
        ScreenState is not (ScreenCardState.Hidden or ScreenCardState.UnsignedBuild or ScreenCardState.DesktopNotSupported
            or ScreenCardState.NoDesktopSession or ScreenCardState.ProtectedFolder);

    /// <summary>
    /// What the person is told under the switch: what turning it on shares and how to stop a bot. Esc is named only
    /// where this computer made it a stop key.
    /// </summary>
    public string? ScreenExplanation =>
        CanAllowScreen ? $"{ScreenSentence} {(Screen.EscStops ? EscStopsSentence : PauseStopsSentence)}" : null;

    /// <summary>
    /// The lines of the check panel: one sentence and at most one fix for each condition the screen needs. They are
    /// there once the person turned the switch on, and where the switch cannot be turned, to say why. Before that
    /// nothing is listed, because nothing is asked of the person before they ask for the screen.
    /// </summary>
    public IReadOnlyList<ScreenCheckRow> ScreenCheckRows =>
        ScreenState is not ScreenCardState.Hidden && (Screen.Allowed || !CanAllowScreen) ? ScreenCheckPanel.Rows(Screen) : [];

    /// <summary>What the panel says while it is closed.</summary>
    public string ScreenCheckSummary => ScreenCheckPanel.Summary(ScreenCheckRows);

    /// <summary>The same lines as JSON, for "Copy details".</summary>
    public string ScreenDetails => ScreenCheckPanel.Json(Screen);

    /// <summary>
    /// The self-test is offered once every check passed and while no bot holds the screen, since it uses the screen
    /// itself.
    /// </summary>
    public bool CanTestScreen =>
        ScreenState is ScreenCardState.On && ScreenCheckRows is { Count: > 0 } rows && rows.All(row => row.Passed)
        && Screen.SelfTest is not ScreenSelfTest.Running;

    /// <summary>How the self-test went, in one sentence, or null before one was run.</summary>
    public string? ScreenTestResult => ScreenCheckRows.Count > 0 ? ScreenCheckPanel.SelfTestSentence(Screen.SelfTest) : null;

    /// <summary>"Atlas is using Mail" while a bot uses the screen, "Paused" while the person stopped it, else null.</summary>
    public string? ScreenActivity => ScreenState switch
    {
        ScreenCardState.Paused => PausedWords,
        ScreenCardState.InUse => UsingWords(Screen.Bot, Screen.App),
        _ => null,
    };

    /// <summary>The second switch is there only while the first is on.</summary>
    public bool ShowsTakeOver => CanAllowScreen && Screen.Allowed;

    /// <summary>
    /// The switches under "Advanced", there only while the screen's own switch is on. Each is off until the person
    /// turns it on, and each says in one line what turning it on risks.
    /// </summary>
    public IReadOnlyList<ScreenFreedomRow> ScreenFreedoms => ShowsTakeOver
        ?
        [
            Row(ScreenFreedom.EveryApp, EveryAppWords, EveryAppRisk),
            Row(ScreenFreedom.GuardedApps, GuardedAppsWords, GuardedAppsRisk),
            Row(ScreenFreedom.AnyKeys, AnyKeysWords, AnyKeysRisk),
            Row(ScreenFreedom.AnyText, AnyTextWords, AnyTextRisk),
        ]
        : [];

    /// <summary>What "Advanced" says while it is closed, so a safeguard that is off is never out of sight.</summary>
    public string ScreenFreedomsSummary => ScreenFreedoms.Count(row => row.On) switch
    {
        0 => EveryLimitOnWords,
        1 => "1 safeguard is off",
        var off => $"{off} safeguards are off",
    };

    /// <summary>
    /// The apps the person chose "Always allow" for, shown whenever there is one to remove, the switch on or off. The
    /// list holds one row for each app the person pressed "Always allow" for on this computer, and nothing else adds
    /// to it.
    /// </summary>
    public IReadOnlyList<AllowedScreenApp> AllowedApps => ScreenState is ScreenCardState.Hidden ? [] : Screen.Apps;

    /// <summary>The server's row for this computer, once its list names it.</summary>
    public ComputerRow? ThisComputerRow =>
        ThisComputer.ConnectorId is { } id ? Computers.FirstOrDefault(row => row.Id == id) : null;

    /// <summary>True while the sheet that chooses the bots of one computer is open.</summary>
    public bool BotsOpen => BotsFor is not null;

    public string BotsComputerName => Computers.FirstOrDefault(row => row.Id == BotsFor)?.Name ?? string.Empty;

    public string BotsSheetTitleWords => BotsSheetTitle(BotsComputerName);

    /// <summary>What the switch in the sheet means as it stands now.</summary>
    public string BotsSentence => Computers.FirstOrDefault(row => row.Id == BotsFor)?.Platform is "chromium"
        ? OnlyChosenDraft ? ChosenBrowserBotsSheetSentence : AllBrowserBotsSheetSentence
        : OnlyChosenDraft ? ChosenSheetSentence : AllBotsSheetSentence;

    public bool BotsLoading => BotsOpen && SpaceBots is null && BotsProblem is null;

    public bool NoBots => SpaceBots is { Count: 0 };

    /// <summary>True when the space's bots could not be read: the sheet offers to try again, and Save waits for them.</summary>
    public bool BotsLoadFailed => BotsOpen && SpaceBots is null && BotsProblem is not null;

    public bool CanSaveBots => SpaceBots is not null && !BotsSaving;

    /// <summary>The space's bots whose name holds what was typed, by name, each with its tick in the draft.</summary>
    public IReadOnlyList<BotChoiceRow> BotChoices =>
        SpaceBots is not { } found
            ? []
            : [.. found
                .Where(bot => BotQuery.Length == 0 || bot.Name.Contains(BotQuery.Trim(), StringComparison.CurrentCultureIgnoreCase))
                .OrderBy(bot => bot.Name, StringComparer.CurrentCultureIgnoreCase)
                .ThenBy(bot => bot.Id)
                .Select(bot => new BotChoiceRow(bot.Id, bot.Name, chosenDraft.Contains(bot.Id)))];

    /// <summary>Every listed computer but this one, which has its own card.</summary>
    public IReadOnlyList<ComputerRow> OtherComputers =>
        ThisComputer.ConnectorId is { } id ? [.. Computers.Where(row => row.Id != id)] : Computers;

    /// <summary>True once a generated pairing code has reached its expiry time.</summary>
    public bool PairingExpired =>
        pairingCode is not null
        && (pairingExpired || (pairingExpiresAt is { } expires && time.GetUtcNow() >= expires));

    /// <summary>
    /// The one-time pairing command built from the origin the client is signed in to, or null while loading, failed,
    /// closed, or expired.
    /// </summary>
    public string? PairingCommand =>
        pairingCode is { Length: > 0 } code && !PairingExpired
            ? BuildCommand(api.Origin, code)
            : null;

    /// <summary>When the current pairing code expires, if one is active.</summary>
    public DateTimeOffset? PairingExpiresAt => pairingExpiresAt;

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    #endregion

    #region Public Methods

    public static string BuildCommand(string origin, string code) =>
        $"drover-connector {origin.TrimEnd('/')} {code}";

    public static string RemoveAccessibleName(string computerName) => $"Remove {computerName}";

    public static string ChooseBotsAccessibleName(string computerName) => $"Choose the bots that can use {computerName}";

    public static string BotsSheetTitle(string computerName) => $"Bots that can use {computerName}";

    /// <summary>Which bots may use a computer, in one line: every bot, none yet, or the first three chosen by name.</summary>
    public static string BotsWordsOf(bool onlyChosen, IReadOnlyList<string> names) =>
        (onlyChosen, names.Count) switch
        {
            (false, _) => AllBotsWords,
            (true, 0) => NoChosenBotWords,
            (true, 1) => $"Only {names[0]} can use it.",
            (true, <= 3) => $"Only {string.Join(", ", names.Take(names.Count - 1))} and {names[^1]} can use it.",
            _ => $"Only {string.Join(", ", names.Take(3))} and {names.Count - 3} more can use it.",
        };

    public static string BrowserBotsWordsOf(bool onlyChosen, IReadOnlyList<string> names) =>
        (onlyChosen, names.Count) switch
        {
            (false, _) => "Every bot is eligible for this browser.",
            (true, 0) => "No bot is eligible for this browser until you choose one.",
            (true, 1) => $"Only {names[0]} is eligible for this browser.",
            (true, <= 3) =>
                $"Only {string.Join(", ", names.Take(names.Count - 1))} and {names[^1]} are eligible for this browser.",
            _ => $"Only {string.Join(", ", names.Take(3))} and {names.Count - 3} more are eligible for this browser.",
        };

    public static string CommandAccessibleName(string command) => $"{CommandLabel}: {command}";

    public static string RemoveFolderAccessibleName(string folder) => $"Stop offering {folder}";

    public static string RemoveAppAccessibleName(string app) => $"Remove {app} from the apps bots may always use";

    /// <summary>"Atlas is using Mail". Before the bot has acted in an app, it is using the screen.</summary>
    public static string UsingWords(string? bot, string? app) =>
        $"{(string.IsNullOrWhiteSpace(bot) ? "A bot" : bot)} is using {(string.IsNullOrWhiteSpace(app) ? "this screen" : app)}";

    public static string FormatStatus(bool connected, DateTimeOffset? lastSeenAt, DateTimeOffset now)
    {
        if (connected)
        {
            return ConnectedWords;
        }

        if (lastSeenAt is not { } seen)
        {
            return NotConnectedYetWords;
        }

        var ago = now > seen ? now - seen : TimeSpan.Zero;
        return ago switch
        {
            { TotalMinutes: < 1 } => "Last seen just now",
            { TotalMinutes: < 2 } => "Last seen a minute ago",
            { TotalHours: < 1 } => $"Last seen {(int)ago.TotalMinutes} minutes ago",
            { TotalHours: < 2 } => "Last seen an hour ago",
            { TotalDays: < 1 } => $"Last seen {(int)ago.TotalHours} hours ago",
            { TotalDays: < 2 } => "Last seen a day ago",
            { TotalDays: < 30 } => $"Last seen {(int)ago.TotalDays} days ago",
            _ => $"Last seen {seen.ToLocalTime().ToString("d MMM, HH:mm", CultureInfo.CurrentCulture)}",
        };
    }

    public bool IsRemoving(Guid connectorId) => RemovingId == connectorId;

    public async Task Open()
    {
        if (thisComputer is not null && !listening)
        {
            listening = true;
            thisComputer.Changed += ThisComputerChanged;
        }

        try
        {
            if (await session.Load() is not null)
            {
                await Load();
            }

            // The person may have changed a system setting since the card was last shown.
            await Here(here => here.CheckScreen());
            WatchScreenChecks();
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    public async Task Load()
    {
        var ticket = ++loadGeneration;
        LoadProblem = null;
        ActionProblem = null;

        try
        {
            var found = await api.ListConnectors(SpaceId);
            if (ticket == loadGeneration)
            {
                var now = time.GetUtcNow();
                Computers = [.. found.Select(connector => ToRow(connector, now))];
                Loaded = true;
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != loadGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    /// <summary>Opens the pairing sheet and asks the server for a one-time pairing code.</summary>
    public async Task AddComputer()
    {
        var ticket = ++pairingGeneration;
        CancelPairingWatch();
        pairingCode = null;
        pairingExpiresAt = null;
        pairingExpired = false;
        PairingProblem = null;
        ActionProblem = null;
        PairingOpen = true;
        PairingLoading = true;
        NotifyPairingChanged();

        try
        {
            var pairing = await api.CreateConnectorPairing(SpaceId);
            if (ticket != pairingGeneration)
            {
                return;
            }

            pairingCode = pairing.Code;
            pairingExpiresAt = pairing.ExpiresAt;
            pairingExpired = time.GetUtcNow() >= pairing.ExpiresAt;
            PairingLoading = false;
            NotifyPairingChanged();

            if (!pairingExpired)
            {
                StartPairingWatch(ticket, pairing.ExpiresAt);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != pairingGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            PairingLoading = false;
            PairingProblem = Failures.Sentence(exception);
            NotifyPairingChanged();
        }
    }

    public void ClosePairing()
    {
        pairingGeneration++;
        CancelPairingWatch();
        pairingCode = null;
        pairingExpiresAt = null;
        pairingExpired = false;
        PairingProblem = null;
        PairingLoading = false;
        PairingOpen = false;
        NotifyPairingChanged();
    }

    public async Task Remove(Guid connectorId)
    {
        if (RemovingId == connectorId)
        {
            return;
        }

        RemovingId = connectorId;
        ActionProblem = null;

        try
        {
            await api.RemoveConnector(SpaceId, connectorId);
            Computers = [.. Computers.Where(row => row.Id != connectorId)];
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            ActionProblem = Failures.Sentence(exception);
        }
        finally
        {
            if (RemovingId == connectorId)
            {
                RemovingId = null;
            }
        }
    }

    /// <summary>Picks a folder of this computer for the space's bots, pairing this computer first when it is not yet.</summary>
    public async Task AddFolder()
    {
        await Here(here => here.AddFolder(SpaceId));
        await reloading;
    }

    public Task RemoveFolder(string folder) => Here(here => here.RemoveFolder(SpaceId, folder));

    public Task SetAllowRoutines(bool allowed) => Here(here => here.SetAllowRoutines(SpaceId, allowed));

    public Task SetAllowShared(bool allowed) => Here(here => here.SetAllowShared(SpaceId, allowed));

    public async Task StopSharing()
    {
        await Here(here => here.StopSharing(SpaceId));
        await Load();
    }

    /// <summary>"Let bots use this screen". Kept on this computer; the server hears of it only through the connector.</summary>
    public Task SetAllowScreen(bool allowed) =>
        CanAllowScreen || !allowed ? Here(here => here.SetAllowScreen(allowed)) : Task.CompletedTask;

    public Task SetTakeOver(bool allowed) => Here(here => here.SetTakeOver(allowed));

    /// <summary>The button of a line of the check panel. A line with no fix has no button.</summary>
    public Task FixScreen(ScreenFix fix) => fix is ScreenFix.None ? Task.CompletedTask : Here(here => here.FixScreen(fix));

    /// <summary>"Test this screen": the driver reads a small window the app opens and clicks its button.</summary>
    public Task TestScreen() => CanTestScreen ? Here(here => here.TestScreen()) : Task.CompletedTask;

    /// <summary>One switch under "Advanced". Kept on this computer; no request goes to the server.</summary>
    public Task SetScreenFreedom(ScreenFreedom freedom, bool allowed) =>
        ShowsTakeOver ? Here(here => here.SetScreenFreedom(freedom, allowed)) : Task.CompletedTask;

    public void PauseScreen() => thisComputer?.PauseScreen();

    public void ResumeScreen() => thisComputer?.ResumeScreen();

    public void RemoveAllowedApp(string id) => thisComputer?.RemoveAllowedApp(id);

    /// <summary>Opens the sheet that chooses which bots may use a computer, with its choice as the server has it.</summary>
    public async Task OpenBots(Guid connectorId)
    {
        if (Computers.FirstOrDefault(row => row.Id == connectorId) is not { } row)
        {
            return;
        }

        var ticket = ++botsGeneration;
        chosenDraft.Clear();
        chosenDraft.UnionWith((row.ChosenBots ?? []).Select(bot => bot.Id));
        OnlyChosenDraft = row.OnlyChosenBots;
        BotQuery = string.Empty;
        BotsProblem = null;
        SpaceBots = null;
        BotsFor = connectorId;

        try
        {
            var found = await api.ListBots(SpaceId);

            if (ticket == botsGeneration)
            {
                SpaceBots = found;
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != botsGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            BotsProblem = Failures.Sentence(exception);
        }
    }

    /// <summary>Reads the space's bots again after a failed read, keeping the draft.</summary>
    public async Task RetryBots()
    {
        if (BotsFor is not { } connectorId || !BotsLoadFailed)
        {
            return;
        }

        var ticket = ++botsGeneration;
        BotsProblem = null;

        try
        {
            var found = await api.ListBots(SpaceId);

            if (ticket == botsGeneration && BotsFor == connectorId)
            {
                SpaceBots = found;
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != botsGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            BotsProblem = Failures.Sentence(exception);
        }
    }

    public void SetOnlyChosenBots(bool onlyChosen) => OnlyChosenDraft = onlyChosen;

    public void SetBotChosen(Guid botId, bool chosen)
    {
        if (chosen ? chosenDraft.Add(botId) : chosenDraft.Remove(botId))
        {
            OnPropertyChanged(nameof(BotChoices));
        }
    }

    /// <summary>Sends the draft. The ticks are kept with the switch off, so turning it on again finds them.</summary>
    public async Task SaveBots()
    {
        if (BotsFor is not { } connectorId || !CanSaveBots)
        {
            return;
        }

        BotsSaving = true;
        BotsProblem = null;

        try
        {
            var saved = await api.SetConnectorBots(SpaceId, connectorId, new ConnectorBotsRequest(OnlyChosenDraft, [.. chosenDraft]));
            var row = ToRow(saved, time.GetUtcNow());
            Computers = [.. Computers.Select(existing => existing.Id == connectorId ? row : existing)];
            CloseBots();
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            BotsProblem = Failures.Sentence(exception);
        }
        finally
        {
            BotsSaving = false;
        }
    }

    public void CloseBots()
    {
        botsGeneration++;
        BotsFor = null;
        SpaceBots = null;
        BotsProblem = null;
        BotQuery = string.Empty;
        chosenDraft.Clear();
    }

    /// <summary>Drops in-flight loads and cancels any active code-expiry timer when leaving the screen.</summary>
    public void Leave()
    {
        loadGeneration++;
        pairingGeneration++;
        botsGeneration++;
        CancelPairingWatch();
        screenWatch?.Cancel();
        screenWatch?.Dispose();
        screenWatch = null;
        if (thisComputer is not null && listening)
        {
            listening = false;
            thisComputer.Changed -= ThisComputerChanged;
        }
    }

    #endregion

    #region Private Methods

    private static ComputerRow ToRow(ConnectorSummary connector, DateTimeOffset now)
    {
        List<string> allowances = [];
        if (connector.AllowRoutines)
        {
            allowances.Add(RoutinesAllowedWords);
        }

        if (connector.AllowShared)
        {
            allowances.Add(SharedConversationsAllowedWords);
        }

        List<string> folders =
        [
            .. connector.Folders.Select(folder => string.IsNullOrWhiteSpace(folder.Path) ? folder.Name : folder.Path),
        ];

        var phone = connector.Platform is "android";
        var chosen = connector.ChosenBots ?? [];

        return new ComputerRow(
            connector.Id,
            connector.Name,
            connector.Platform,
            connector.Version,
            folders,
            connector.Connected,
            connector is { Platform: "chromium", LastSeenAt: null }
                ? "Browser access is off"
                : FormatStatus(connector.Connected, connector.LastSeenAt, now),
            connector.AllowRoutines,
            connector.AllowShared,
            allowances,
            RemoveAccessibleName(connector.Name),
            OffersFolders: connector.Platform != "chromium" && (!phone || folders.Count > 0),
            ScreenWords: ScreenWordsOf(connector, phone),
            OnlyChosenBots: connector.OnlyChosenBots,
            ChosenBots: chosen,
            BotsWords: connector.Platform is "chromium"
                ? BrowserBotsWordsOf(connector.OnlyChosenBots, [.. chosen.Select(bot => bot.Name)])
                : BotsWordsOf(connector.OnlyChosenBots, [.. chosen.Select(bot => bot.Name)]),
            ChooseBotsLabel: ChooseBotsAccessibleName(connector.Name));
    }

    // A computer that offers its screen says so. A phone exists only to offer its screen, so one that offers none now
    // says that too, rather than nothing.
    private static string? ScreenWordsOf(ConnectorSummary connector, bool phone) =>
        connector.Screen is not null ? OffersScreenWords
        : phone ? PausedOrOffWords
        : null;

    private ScreenFreedomRow Row(ScreenFreedom freedom, string label, string risk) =>
        new(freedom, label, risk, Screen.Freedoms?.Contains(freedom) ?? false);

    private Task Here(Func<IThisComputer, Task> act) => thisComputer is null ? Task.CompletedTask : act(thisComputer);

    // A computer paired from here shows in the server's list once it is read again; it is read once for each pairing.
    private void ThisComputerChanged()
    {
        OnPropertyChanged(nameof(ThisComputer));
        OnPropertyChanged(nameof(Screen));
        OnPropertyChanged(nameof(ThisComputerStatus));
        OnPropertyChanged(nameof(ThisComputerRow));
        OnPropertyChanged(nameof(OtherComputers));
        OnPropertyChanged(nameof(IsEmpty));

        if (ThisComputer.ConnectorId is { } id && Loaded && reloadedFor != id && Computers.All(row => row.Id != id))
        {
            reloadedFor = id;
            reloading = Load();
        }
    }

    /// <summary>
    /// Asks the system again every second for as long as the card is open and a line of the panel has not passed, so
    /// a permission the person grants in the system's settings shows here without a press. Nothing is asked while
    /// every line passed or none is shown.
    /// </summary>
    private void WatchScreenChecks()
    {
        if (thisComputer is null || screenWatch is not null)
        {
            return;
        }

        var watch = new CancellationTokenSource();
        screenWatch = watch;
        _ = WatchScreenChecks(thisComputer, watch.Token);
    }

    private async Task WatchScreenChecks(IThisComputer here, CancellationToken cancellationToken)
    {
        using var timer = new PeriodicTimer(ScreenCheckEvery, time);

        try
        {
            while (await timer.WaitForNextTickAsync(cancellationToken))
            {
                if (ScreenCheckRows.Any(row => !row.Passed))
                {
                    await here.CheckScreen();
                }
            }
        }
        catch (OperationCanceledException stopped) when (cancellationToken.IsCancellationRequested)
        {
            logger.LogDebug(stopped, "The watch of the screen's checks stopped");
        }
    }

    private void StartPairingWatch(int ticket, DateTimeOffset expiresAt)
    {
        var watch = new CancellationTokenSource();
        pairingWatch = watch;
        _ = WatchPairingExpiry(ticket, expiresAt, watch.Token);
    }

    private async Task WatchPairingExpiry(int ticket, DateTimeOffset expiresAt, CancellationToken cancellationToken)
    {
        var remaining = expiresAt - time.GetUtcNow();
        if (remaining > TimeSpan.Zero)
        {
            try
            {
                await Task.Delay(remaining, time, cancellationToken);
            }
            catch (OperationCanceledException stopped) when (cancellationToken.IsCancellationRequested)
            {
                logger.LogDebug(stopped, "The pairing code expiry watch stopped");
                return;
            }
        }

        if (!cancellationToken.IsCancellationRequested && ticket == pairingGeneration && PairingOpen)
        {
            pairingExpired = true;
            NotifyPairingChanged();
        }
    }

    private void CancelPairingWatch()
    {
        if (pairingWatch is { } existing)
        {
            pairingWatch = null;
            existing.Cancel();
            existing.Dispose();
        }
    }

    private void NotifyPairingChanged()
    {
        OnPropertyChanged(nameof(PairingCommand));
        OnPropertyChanged(nameof(PairingExpired));
        OnPropertyChanged(nameof(PairingExpiresAt));
    }

    #endregion
}
