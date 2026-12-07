namespace Drover.Presentation.ViewModels;

/// <summary>
/// Approvals for every bot. Its job: let an owner or admin choose, once for the space, which calls on a tool set to Ask
/// still need a person, and say exactly what the choice means. Every member reads it; owners and admins change it. The
/// server checks the role and the levels this server allows: this only keeps a control a person cannot use from
/// looking ready.
/// </summary>
public sealed partial class ApprovalsViewModel(DroverApi api, SessionState session, ILogger<ApprovalsViewModel> logger) : ObservableObject
{
    #region Private Fields

    public const string ScreenTitle = "Approvals";

    public const string Job =
        "Choose when bots in this space stop for a person before using a tool set to Ask. A bot can choose its own level in its editor.";

    public const string LevelLabel = "Approvals for all bots";

    public const string LockLabel = "Keep every bot at least this careful";

    public const string LockAbout = "When this is off, a bot can choose a looser level of its own in its editor.";

    public const string Unchanged = "Tools set to Off stay off, tools set to Allow run, and no rule changes.";

    public const string MemberNote = "Owners and admins change the approval level. You can read it.";

    public const string Loading = "Loading the approval level.";

    public const string LoadFailedTitle = "DroverHand could not load the approval level";

    public const string TryAgain = "Try again";

    public const string SaveLabel = "Save changes";

    public const string Saving = "Saving the approval level.";

    public const string Saved = "Saved. The next tool call of every bot on the space's level uses it.";

    private int loadGeneration;

    private SpaceApprovalsResponse? saved;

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
    [NotifyPropertyChangedFor(nameof(HasChanges), nameof(About))]
    private string level = ApprovalWords.Writes;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasChanges))]
    private bool locked;

    #endregion

    #region Properties

    public ProjectScreenState State => (LoadProblem, Loaded) switch
    {
        ({ }, _) => ProjectScreenState.Failed,
        (_, false) => ProjectScreenState.Loading,
        _ => ProjectScreenState.Ready,
    };

    public bool CanManage => session.Space?.Role is "owner" or "admin";

    /// <summary>The levels this server lets the space choose, strictest first.</summary>
    public IReadOnlyList<string> Available => saved?.Available ?? [ApprovalWords.Writes];

    /// <summary>The levels as the picker lists them.</summary>
    public IReadOnlyList<ChoiceOption> Choices => [.. Available.Select(choice => new ChoiceOption(choice, ApprovalWords.Title(choice)))];

    /// <summary>What the chosen level means, in one sentence.</summary>
    public string About => ApprovalWords.About(Level);

    /// <summary>Said when the server keeps some levels out of reach, or holds the saved level stricter than it was chosen.</summary>
    public string? ServerNote =>
        saved is { } stored && (stored.Available.Count < ApprovalWords.All.Count || stored.InForce != stored.Level)
            ? ApprovalWords.ServerFloor(stored.Available.Count > 0 ? stored.Available[^1] : ApprovalWords.Writes)
            : null;

    public bool HasChanges => CanManage && saved is not null && (Level != saved.Level || Locked != saved.Locked);

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    #endregion

    #region Public Methods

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
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ApprovalsViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    public async Task Load()
    {
        var ticket = ++loadGeneration;
        LoadProblem = null;

        try
        {
            var stored = await api.GetSpaceApprovals(SpaceId);
            if (ticket == loadGeneration)
            {
                Show(stored);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != loadGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ApprovalsViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    /// <summary>Drops a load that is still in flight, so its answer cannot replace a later one.</summary>
    public void Leave() => loadGeneration++;

    public void Choose(string value)
    {
        if (CanManage && Available.Contains(value))
        {
            Level = value;
            Notice = null;
        }
    }

    public void Lock(bool on)
    {
        if (CanManage)
        {
            Locked = on;
            Notice = null;
        }
    }

    public async Task Save()
    {
        if (!HasChanges || Working is not null)
        {
            return;
        }

        Working = Saving;
        Problem = null;
        Notice = null;

        try
        {
            Show(await api.SetSpaceApprovals(SpaceId, new(Level, Locked)));
            Notice = Saved;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ApprovalsViewModel));
            Problem = Failures.Sentence(exception);
        }
        finally
        {
            Working = null;
        }
    }

    #endregion

    #region Private Methods

    private void Show(SpaceApprovalsResponse stored)
    {
        saved = stored;
        // A level the server has since stopped allowing is shown as the one in force, which a save then stores.
        Level = stored.Available.Contains(stored.Level) ? stored.Level : stored.InForce;
        Locked = stored.Locked;
        Loaded = true;
        OnPropertyChanged(nameof(Available));
        OnPropertyChanged(nameof(Choices));
        OnPropertyChanged(nameof(ServerNote));
        OnPropertyChanged(nameof(HasChanges));
    }

    #endregion
}
