namespace Drover.Presentation.ViewModels;

/// <summary>
/// Bot defaults. Its job: let an owner or admin choose, once for the space, what every new bot starts with, and push one
/// changed default to the bots already there after seeing exactly which bots change. Every member reads it; owners and
/// admins change it. The server checks the role, each default against the deployment, and the list before it applies
/// one: this only keeps a control a person cannot use from looking ready.
/// </summary>
public sealed partial class BotDefaultsViewModel(DroverApi api, SessionState session, ILogger<BotDefaultsViewModel> logger) : ObservableObject
{
    #region Private Fields

    public const string ScreenTitle = "Bot defaults";

    public const string Job =
        "Choose what a new bot in this space starts with, whoever makes it. Bots already here keep their settings until you apply a default to them.";

    public const string MemberNote = "Owners and admins change the bot defaults. You can read them.";

    public const string Loading = "Loading the bot defaults.";

    public const string LoadFailedTitle = "DroverHand could not load the bot defaults";

    public const string TryAgain = "Try again";

    public const string SaveLabel = "Save changes";

    public const string Saving = "Saving the bot defaults.";

    public const string Saved = "Saved. New bots start from these. Bots already here did not change.";

    public const string ModelLabel = "Model";

    public const string EachBotChooses = "Chosen when the bot is made";

    public const string MemoryLabel = "New bots remember people";

    public const string SpeakLabel = "Reads aloud with";

    public const string LiveLabel = "Holds calls with";

    public const string SpaceVoice = "The space's voice";

    public const string SandboxLabel = "Sandbox";

    public const string NetworkLabel = "Sandbox network";

    public const string DesktopLabel = "Sandbox has a screen";

    public const string StepsLabel = "Model calls per run";

    public const string TokensLabel = "Tokens per run";

    public const string HandoffsLabel = "Handoffs per run";

    public const string SpaceLimit = "The space's limit";

    public const string ChangeableLabel = "A bot may choose a looser setting";

    public const string ChangeableAbout = "When this is off, a bot may only choose something stricter in its editor.";

    public const string ApplyLabel = "Apply to all bots";

    public const string SaveFirst = "Save your changes before applying a default to the bots already here.";

    public const string Listing = "Listing the bots this would change.";

    public const string NothingToChange = "Every bot already has this default. Nothing would change.";

    public const string ConfirmLabel = "Change these bots";

    public const string CancelLabel = "Cancel";

    public const string Applying = "Changing the bots.";

    public const string UnreadableLimit = "Write each limit as a whole number, or leave it empty for the space's limit.";

    public const string ListChangedNote = "The bots changed since the list was made. This is the list as it is now.";

    private int loadGeneration;

    private SpaceBotDefaultsResponse? saved;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    private bool loaded;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    private string? loadProblem;

    [ObservableProperty]
    private string? problem;

    [ObservableProperty]
    private string? working;

    [ObservableProperty]
    private string? notice;

    [ObservableProperty]
    private IReadOnlyList<ChoiceOption> modelChoices = [new(string.Empty, EachBotChooses)];

    [ObservableProperty]
    private IReadOnlyList<ChoiceOption> speakChoices = [new(string.Empty, SpaceVoice)];

    [ObservableProperty]
    private IReadOnlyList<ChoiceOption> liveChoices = [new(string.Empty, SpaceVoice)];

    /// <summary>The setting whose "Apply to all bots" list is open, or null.</summary>
    [ObservableProperty]
    private BotDefaultsPreview? preview;

    [ObservableProperty]
    private string? previewNote;

    private string maxStepsText = string.Empty;

    private string maxTokensText = string.Empty;

    private string maxHandoffsText = string.Empty;

    #endregion

    #region Properties

    public ProjectScreenState State => (LoadProblem, Loaded) switch
    {
        ({ }, _) => ProjectScreenState.Failed,
        (_, false) => ProjectScreenState.Loading,
        _ => ProjectScreenState.Ready,
    };

    public bool CanManage => session.Space?.Role is "owner" or "admin";

    /// <summary>The defaults as they will be saved: what is on the screen now.</summary>
    public BotDefaultsBody Draft { get; private set; } = Empty;

    public bool HasChanges => CanManage && saved is not null && (ToSave != saved.Defaults || !LimitsReadable);

    /// <summary>The model chosen, as its picker's value: the connection and model, or empty when each bot chooses.</summary>
    public string Model => Draft.ModelConnectionId is { } connection ? ChoiceValue(connection, Draft.Model ?? string.Empty) : string.Empty;

    public string Speak => Draft.Voice?.Speak is { } speak ? ChoiceValue(speak.ConnectionId, speak.Model ?? string.Empty) : string.Empty;

    public string Live => Draft.Voice?.Live is { } live ? ChoiceValue(live.ConnectionId, live.Model ?? string.Empty) : string.Empty;

    public IReadOnlyList<ChoiceOption> SandboxChoices { get; } =
    [
        new("none", "No sandbox"),
        new("private", "Its own sandbox"),
        new("subtree", "Shared with the bots beneath it"),
    ];

    /// <summary>Off always; open where this server lets a sandbox reach the internet.</summary>
    public IReadOnlyList<ChoiceOption> NetworkChoices =>
        saved is { OpenNetworkAllowed: false }
            ? [new("off", "No network")]
            : [new("off", "No network"), new("open", "Open internet")];

    public bool HasSandbox => Draft.SandboxPolicy != "none";

    public bool DesktopAllowed => saved?.DesktopAllowed ?? false;

    public string MaxSteps => maxStepsText;

    public string MaxTokens => maxTokensText;

    public string MaxHandoffs => maxHandoffsText;

    /// <summary>The confirm button's words, with the count, so the person knows how many bots it changes.</summary>
    public string ConfirmWords => Preview is { Changes.Count: var count }
        ? count == 1 ? "Change 1 bot" : $"Change {count} bots"
        : ConfirmLabel;

    /// <summary>The words under a setting's "Apply to all bots": why it is off, or nothing.</summary>
    public string? ApplyHint => HasChanges ? SaveFirst : null;

    public bool CanApply => CanManage && !HasChanges && Working is null && saved is not null;

    private BotDefaultsBody ToSave => Draft with { MaxSteps = Number(maxStepsText), MaxTokens = Number(maxTokensText), MaxDelegations = Number(maxHandoffsText) };

    private bool LimitsReadable => new[] { maxStepsText, maxTokensText, maxHandoffsText }.All(text => text.Trim().Length == 0 || Number(text) is not null);

    private static BotDefaultsBody Empty => new(null, null, false, true, null, "none", "off", false, true, null, null, null, true);

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    #endregion

    #region Public Methods

    public static string ChoiceValue(Guid connectionId, string model) => $"{connectionId}|{model}";

    public async Task Open()
    {
        try
        {
            if (await session.Load() is not null)
            {
                await Load();
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(BotDefaultsViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    public async Task Load()
    {
        var ticket = ++loadGeneration;
        LoadProblem = null;

        try
        {
            var stored = await api.GetBotDefaults(SpaceId);
            var models = await ReadModels();
            var voice = await ReadVoice();
            if (ticket != loadGeneration)
            {
                return;
            }

            ModelChoices = [new(string.Empty, EachBotChooses), .. models];
            SpeakChoices = [new(string.Empty, SpaceVoice), .. voice.Speak];
            LiveChoices = [new(string.Empty, SpaceVoice), .. voice.Live];
            Show(stored);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != loadGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(BotDefaultsViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    /// <summary>Drops a load that is still in flight, so its answer cannot replace a later one.</summary>
    public void Leave() => loadGeneration++;

    public void ChooseModel(string value) => Edit(draft => Read(value) is { } chosen
        ? draft with { ModelConnectionId = chosen.ConnectionId, Model = chosen.Model }
        : draft with { ModelConnectionId = null, Model = null });

    public void ChooseMemory(bool on) => Edit(draft => draft with { MemoryEnabled = on });

    public void MemoryChangeable(bool on) => Edit(draft => draft with { MemoryChangeable = on });

    public void ChooseSpeak(string value) => Edit(draft => draft with { Voice = Voice(Choice(value), draft.Voice?.Live) });

    public void ChooseLive(string value) => Edit(draft => draft with { Voice = Voice(draft.Voice?.Speak, Choice(value)) });

    public void ChooseSandbox(string value) => Edit(draft => value == "none"
        ? draft with { SandboxPolicy = value, SandboxNetwork = "off", SandboxDesktop = false }
        : draft with { SandboxPolicy = value });

    public void ChooseNetwork(string value) => Edit(draft => draft with { SandboxNetwork = value });

    public void ChooseDesktop(bool on) => Edit(draft => draft with { SandboxDesktop = on });

    public void SandboxChangeable(bool on) => Edit(draft => draft with { SandboxChangeable = on });

    public void ChooseMaxSteps(string value) => Edit(draft => { maxStepsText = value; return draft; });

    public void ChooseMaxTokens(string value) => Edit(draft => { maxTokensText = value; return draft; });

    public void ChooseMaxHandoffs(string value) => Edit(draft => { maxHandoffsText = value; return draft; });

    public void LimitsChangeable(bool on) => Edit(draft => draft with { LimitsChangeable = on });

    public async Task Save()
    {
        if (!HasChanges || Working is not null)
        {
            return;
        }

        if (!LimitsReadable)
        {
            Problem = UnreadableLimit;
            return;
        }

        Working = Saving;
        Problem = null;
        Notice = null;

        try
        {
            Show(await api.SetBotDefaults(SpaceId, ToSave));
            Notice = Saved;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(BotDefaultsViewModel));
            Problem = Failures.Sentence(exception);
        }
        finally
        {
            Working = null;
            Changed();
        }
    }

    /// <summary>Lists every bot whose <paramref name="setting"/> would change, before anything does.</summary>
    public async Task ListChanges(string setting)
    {
        if (!CanApply)
        {
            return;
        }

        Working = Listing;
        Problem = null;
        Notice = null;
        PreviewNote = null;

        try
        {
            Preview = await api.PreviewBotDefaults(SpaceId, setting);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(BotDefaultsViewModel));
            Problem = Failures.Sentence(exception);
        }
        finally
        {
            Working = null;
            Changed();
        }
    }

    public void CancelApply()
    {
        Preview = null;
        PreviewNote = null;
        Changed();
    }

    /// <summary>
    /// Changes exactly the bots the open list shows. When the bots changed since, nothing changes and the list is read
    /// again, so the person looks at it before pressing again.
    /// </summary>
    public async Task Apply()
    {
        if (Preview is not { Changes.Count: > 0 } shown || !CanApply)
        {
            return;
        }

        Working = Applying;
        Problem = null;

        try
        {
            var changed = await api.ApplyBotDefaults(SpaceId, new(shown.Setting, shown.Fingerprint));
            Preview = null;
            PreviewNote = null;
            Notice = Applied(shown.Setting, changed.Count);
        }
        catch (DroverApiException conflict) when (conflict.StatusCode is HttpStatusCode.Conflict)
        {
            logger.LogInformation(conflict, "The bots changed before a default was applied on the {Screen} screen", nameof(BotDefaultsViewModel));
            Preview = await api.PreviewBotDefaults(SpaceId, shown.Setting);
            PreviewNote = ListChangedNote;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(BotDefaultsViewModel));
            Problem = Failures.Sentence(exception);
        }
        finally
        {
            Working = null;
            Changed();
        }
    }

    public static string Applied(string setting, int count) =>
        count == 1
            ? $"Done. 1 bot now has the space's {BotDefaultChoices.Title(setting).ToLowerInvariant()} default."
            : $"Done. {count} bots now have the space's {BotDefaultChoices.Title(setting).ToLowerInvariant()} default.";

    #endregion

    #region Private Methods

    private void Edit(Func<BotDefaultsBody, BotDefaultsBody> change)
    {
        if (!CanManage || saved is null)
        {
            return;
        }

        Draft = change(Draft);
        Notice = null;
        Preview = null;
        PreviewNote = null;
        Changed();
    }

    private void Show(SpaceBotDefaultsResponse stored)
    {
        saved = stored;
        Draft = stored.Defaults;
        (maxStepsText, maxTokensText, maxHandoffsText) = (Text(stored.Defaults.MaxSteps), Text(stored.Defaults.MaxTokens), Text(stored.Defaults.MaxDelegations));
        Loaded = true;
        Changed();
    }

    // The computed properties read the draft; one notice for all of them keeps the screen in step.
    private void Changed() => OnPropertyChanged(string.Empty);

    private async Task<IReadOnlyList<ChoiceOption>> ReadModels()
    {
        var connections = (await api.ListModelConnections(SpaceId)).ToDictionary(connection => connection.Id, connection => connection.Name);
        var models = await api.ListSpaceModels(SpaceId);
        return
        [
            .. models.Models
                .Where(option => option.ConnectionId is not null)
                .Select(option => new ChoiceOption(
                    ChoiceValue(option.ConnectionId!.Value, option.Model),
                    option.Name,
                    connections.GetValueOrDefault(option.ConnectionId!.Value))),
        ];
    }

    // The models marked for each voice slot. The server's own speech service has no connection, so it is not a default.
    private async Task<(IReadOnlyList<ChoiceOption> Speak, IReadOnlyList<ChoiceOption> Live)> ReadVoice()
    {
        try
        {
            var options = await api.GetVoiceOptions(SpaceId);
            return (Sources(options.Speak), Sources(options.Live));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogInformation(exception, "Voice choices are left out of the {Screen} screen", nameof(BotDefaultsViewModel));
            return ([], []);
        }

        static IReadOnlyList<ChoiceOption> Sources(VoiceSlotResponse slot) =>
        [
            .. slot.Sources
                .Where(source => source.ConnectionId is not null)
                .Select(source => new ChoiceOption(ChoiceValue(source.ConnectionId!.Value, source.Model), source.Model, source.ConnectionName)),
        ];
    }

    private static (Guid ConnectionId, string Model)? Read(string value)
    {
        var bar = value.IndexOf('|', StringComparison.Ordinal);
        return bar > 0 && Guid.TryParse(value[..bar], out var connection) && bar < value.Length - 1
            ? (connection, value[(bar + 1)..])
            : null;
    }

    private static VoiceChoiceBody? Choice(string value) =>
        Read(value) is { } chosen ? new VoiceChoiceBody(chosen.ConnectionId, chosen.Model) : null;

    private static BotVoiceBody? Voice(VoiceChoiceBody? speak, VoiceChoiceBody? live) =>
        speak is null && live is null ? null : new BotVoiceBody(speak, live);

    // An empty field is the space's limit. A number past what the space allows is sent, and the server says so.
    private static int? Number(string value) =>
        int.TryParse(value.Replace(",", string.Empty, StringComparison.Ordinal).Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out var number)
            ? number
            : null;

    private static string Text(int? number) => number?.ToString(CultureInfo.InvariantCulture) ?? string.Empty;

    #endregion
}
