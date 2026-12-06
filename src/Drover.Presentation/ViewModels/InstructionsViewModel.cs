namespace Drover.Presentation.ViewModels;

/// <summary>
/// Instructions written once for every bot. Its job: let an owner or admin write what every bot in the space reads,
/// and let each person choose the style every bot answers them in. Every member reads the space's blocks; owners and
/// admins change them. The style is the person's own, in every space. None of it changes a tool, a rule or a limit.
/// </summary>
public sealed partial class InstructionsViewModel(DroverApi api, SessionState session, ILogger<InstructionsViewModel> logger) : ObservableObject
{
    #region Private Fields

    public const string ScreenTitle = "Instructions";

    public const string Job =
        "Write instructions once and every bot in this space reads them. Each bot reads its own instructions first, then its project's, then the space's, then your style.";

    public const string GrantsNothing = "These only guide what bots write. They change no tool, rule or limit.";

    public const string Loading = "Loading the instructions.";

    public const string LoadFailedTitle = "DroverHand could not load the instructions";

    public const string TryAgain = "Try again";

    public const string StyleTitle = "Your style";

    public const string StyleAbout =
        "Every bot that answers you writes in this style, in every space. Leave it empty to use the space's default.";

    public const string StyleLabel = "How bots write to you";

    public const string StartFromLabel = "Start from";

    public const string ClearStyleLabel = "Clear your style";

    public const string SpaceTitle = "Space instructions";

    public const string SpaceAbout = "Every bot in this space reads these blocks, in this order. A block that is off is kept and given to no bot.";

    public const string MemberNote = "Owners and admins change the space's instructions. You can read them.";

    public const string NoBlocks = "This space adds no instructions yet.";

    public const string AddBlockLabel = "Add a block";

    public const string BlockNameLabel = "Name";

    public const string BlockTextLabel = "Instructions";

    public const string BlockOnLabel = "Give to bots";

    public const string OffBadge = "Off";

    public const string DefaultStyleLabel = "Default style for the space";

    public const string DefaultStyleAbout = "For members who have not chosen a style of their own.";

    public const string NoDefaultStyle = "No default style.";

    public const string SaveLabel = "Save changes";

    public const string Saving = "Saving the instructions.";

    public const string Saved = "Saved. The next run of every bot reads them.";

    public const string NeedsName = "Give every block a name.";

    private int loadGeneration;

    private SpaceInstructionsResponse? savedSpace;

    private string savedStyle = string.Empty;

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
    [NotifyPropertyChangedFor(nameof(HasChanges))]
    private string style = string.Empty;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasChanges))]
    private string defaultStyle = string.Empty;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasChanges), nameof(CanAddBlock), nameof(TotalNote))]
    private IReadOnlyList<InstructionBlockDraft> blocks = [];

    #endregion

    #region Properties

    public ProjectScreenState State => (LoadProblem, Loaded) switch
    {
        ({ }, _) => ProjectScreenState.Failed,
        (_, false) => ProjectScreenState.Loading,
        _ => ProjectScreenState.Ready,
    };

    /// <summary>The server still checks the role. This only keeps a control a person cannot use from looking ready.</summary>
    public bool CanManage => session.Space?.Role is "owner" or "admin";

    public static IReadOnlyList<OutputStylePreset> Presets => OutputStylePresets.All;

    public bool CanAddBlock => CanManage && Blocks.Count < Drover.Contracts.FieldLimits.InstructionBlocks;

    /// <summary>How much of the space's room the blocks use, so a person sees the limit before the server refuses.</summary>
    public string TotalNote =>
        $"{Blocks.Sum(block => block.Text.Trim().Length)} of {Drover.Contracts.FieldLimits.SpaceInstructions} characters across up to {Drover.Contracts.FieldLimits.InstructionBlocks} blocks.";

    public bool StyleChanged => !string.Equals(Style.Trim(), savedStyle, StringComparison.Ordinal);

    public bool SpaceChanged => CanManage && savedSpace is not null
        && (!string.Equals(DefaultStyle.Trim(), savedSpace.DefaultStyle, StringComparison.Ordinal)
            || !Blocks.Select(block => block.ToBlock()).SequenceEqual(savedSpace.Blocks));

    public bool HasChanges => StyleChanged || SpaceChanged;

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
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(InstructionsViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    public async Task Load()
    {
        var ticket = ++loadGeneration;
        LoadProblem = null;

        try
        {
            var space = await api.GetSpaceInstructions(SpaceId);
            var own = await api.GetOutputStyle();
            if (ticket != loadGeneration)
            {
                return;
            }

            Show(space, own.Text);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != loadGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(InstructionsViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    /// <summary>Drops a load that is still in flight, so its answer cannot replace a later one.</summary>
    public void Leave() => loadGeneration++;

    public void UpdateStyle(string value)
    {
        Style = value;
        Notice = null;
    }

    /// <summary>Copies a preset's text into the editor, where the person can change it before saving.</summary>
    public void StartFrom(string presetName)
    {
        if (Presets.FirstOrDefault(preset => preset.Name == presetName) is { } preset)
        {
            UpdateStyle(preset.Text);
        }
    }

    public void ClearStyle() => UpdateStyle(string.Empty);

    public void UpdateDefaultStyle(string value)
    {
        DefaultStyle = value;
        Notice = null;
    }

    public void AddBlock()
    {
        if (CanAddBlock)
        {
            Blocks = [.. Blocks, new InstructionBlockDraft()];
            Notice = null;
        }
    }

    /// <summary>Changes one block in place: its name, its text or whether bots are given it.</summary>
    public void EditBlock(Guid key, Action<InstructionBlockDraft> change)
    {
        if (CanManage && Blocks.FirstOrDefault(block => block.Key == key) is { } block)
        {
            change(block);
            Blocks = [.. Blocks];
            Notice = null;
        }
    }

    public void RemoveBlock(Guid key)
    {
        if (CanManage)
        {
            Blocks = [.. Blocks.Where(block => block.Key != key)];
            Notice = null;
        }
    }

    /// <summary>Moves a block one place earlier (a negative step) or later. Bots read the blocks in this order.</summary>
    public void MoveBlock(Guid key, int step)
    {
        var from = Blocks.ToList().FindIndex(block => block.Key == key);
        var to = from + step;
        if (!CanManage || from < 0 || to < 0 || to >= Blocks.Count)
        {
            return;
        }

        var reordered = Blocks.ToList();
        (reordered[from], reordered[to]) = (reordered[to], reordered[from]);
        Blocks = reordered;
        Notice = null;
    }

    public static string MoveUpLabel(InstructionBlockDraft block) => $"Move {NameOf(block)} up";

    public static string MoveDownLabel(InstructionBlockDraft block) => $"Move {NameOf(block)} down";

    public static string RemoveLabel(InstructionBlockDraft block) => $"Remove {NameOf(block)}";

    /// <summary>Saves the person's style and, for an owner or admin, the space's blocks and default style.</summary>
    public async Task Save()
    {
        if (!HasChanges || Working is not null)
        {
            return;
        }

        if (SpaceChanged && Blocks.Any(block => string.IsNullOrWhiteSpace(block.Name)))
        {
            Problem = NeedsName;
            return;
        }

        Working = Saving;
        Problem = null;
        Notice = null;

        try
        {
            if (StyleChanged)
            {
                await api.SetOutputStyle(new(Style));
                savedStyle = Style.Trim();
                Style = savedStyle;
            }

            if (SpaceChanged)
            {
                var stored = await api.SetSpaceInstructions(SpaceId, new([.. Blocks.Select(block => block.ToBlock())], DefaultStyle));
                Show(stored, savedStyle);
            }

            Notice = Saved;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(InstructionsViewModel));
            Problem = Failures.Sentence(exception);
        }
        finally
        {
            Working = null;
        }
    }

    #endregion

    #region Private Methods

    private void Show(SpaceInstructionsResponse space, string own)
    {
        savedSpace = space;
        savedStyle = own;
        Style = own;
        DefaultStyle = space.DefaultStyle;
        Blocks = [.. space.Blocks.Select(InstructionBlockDraft.From)];
        Loaded = true;
    }

    private static string NameOf(InstructionBlockDraft block) => block.Name.Trim() is { Length: > 0 } name ? name : "the new block";

    #endregion
}
