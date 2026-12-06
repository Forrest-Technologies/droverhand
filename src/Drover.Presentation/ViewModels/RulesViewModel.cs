namespace Drover.Presentation.ViewModels;

/// <summary>
/// The rules every bot in the space follows. Its job: let an owner or admin write a rule once for every bot, lock the
/// ones no bot may be let off, and see how many bots each is off for. Each bot's own rules stay in its editor.
/// </summary>
public sealed class RulesViewModel : ObservableObject, IRuleHolder
{
    #region Private Fields

    public const string ScreenTitle = "Rules";

    public const string Job =
        "Write a rule once and every bot in this space follows it, before its own rules, including bots made later. A rule that is not locked can be switched off for one bot in that bot's Rules section.";

    public const string Loading = "Loading the rules for all bots.";

    public const string LoadFailedTitle = "DroverHand could not load the rules";

    public const string TryAgain = "Try again";

    public const string NoRules = "No rules for all bots yet. Each bot follows only its own.";

    public const string MemberNote = "Owners and admins write the rules for all bots. Each bot's Rules section lists the ones it follows.";

    private readonly DroverApi api;

    private readonly SessionState session;

    private readonly ToastService toasts;

    private readonly ILogger<RulesViewModel> logger;

    private int loadGeneration;

    private bool open;

    #endregion

    #region Constructors

    public RulesViewModel(DroverApi api, SessionState session, ToastService toasts, ILogger<RulesViewModel> logger)
    {
        (this.api, this.session, this.toasts, this.logger) = (api, session, toasts, logger);
        Part = new(this, session, logger);
    }

    #endregion

    #region Properties

    public RulesSectionViewModel Part { get; }

    public IReadOnlyList<BotRuleResponse>? Rules { get; set; }

    public string? LoadProblem { get; private set; }

    public ProjectScreenState State => (LoadProblem, Rules) switch
    {
        ({ }, _) => ProjectScreenState.Failed,
        (_, null) => ProjectScreenState.Loading,
        _ => ProjectScreenState.Ready,
    };

    /// <summary>The server still checks the role. A member is told where the rules are instead of being refused.</summary>
    public bool CanManage => session.Space?.Role is "owner" or "admin";

    public bool NoRulesShown => CanManage && Rules is { Count: 0 } && Part.Draft is null;

    public IReadOnlyList<RuleStarter> ExtensionStarters { get; private set; } = [];

    public bool WrittenPatterns { get; private set; } = true;

    public Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    #endregion

    #region Public Methods

    public async Task Open()
    {
        open = true;

        try
        {
            if (await session.Load() is not null)
            {
                await Load();
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RulesViewModel));
            LoadProblem = Failures.Sentence(exception);
            Notify();
        }
    }

    public async Task Load()
    {
        var ticket = ++loadGeneration;
        LoadProblem = null;
        Rules = null;
        Notify();

        if (!CanManage)
        {
            Rules = [];
            Notify();
            return;
        }

        try
        {
            var options = await api.GetSpaceRuleOptions(SpaceId);
            var rules = await api.ListSpaceRules(SpaceId);
            var starters = await ReadExtensionStarters();
            if (ticket != loadGeneration)
            {
                return;
            }

            (WrittenPatterns, ExtensionStarters, Rules) = (options.WrittenPatterns, starters, rules.ConvertAll(Here));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != loadGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RulesViewModel));
            LoadProblem = Failures.Sentence(exception);
        }

        Notify();
    }

    /// <summary>Drops a load that is still in flight, and what the section was writing.</summary>
    public void Leave()
    {
        loadGeneration++;
        open = false;
        Part.Reset();
    }

    public void Notify() => OnPropertyChanged(string.Empty);

    #endregion

    #region Interface Implementations

    bool IRuleHolder.ForAllBots => true;

    string IRuleHolder.SentenceRules => SentenceRuleOffer.TurnedOff;

    IReadOnlyList<string> IRuleHolder.RuleToolNames => [];

    string IRuleHolder.RepliesOf => "Every bot";

    void IRuleHolder.OfferRuleUndo(BotRuleResponse rule) =>
        toasts.Show(
            RulesSectionViewModel.RemovedAnnouncement(rule),
            ToastKind.Info,
            new ToastAction("Undo", () => PutBack(rule, SpaceId), RulesSectionViewModel.UndoName(rule)));

    async Task<BotRuleResponse> IRuleHolder.CreateRule(BotRuleBody body) => Here(await api.CreateSpaceRule(SpaceId, body));

    async Task<BotRuleResponse> IRuleHolder.UpdateRule(Guid ruleId, BotRuleBody body) =>
        Here(await api.UpdateSpaceRule(SpaceId, ruleId, body));

    Task IRuleHolder.RemoveRule(Guid ruleId) => api.RemoveSpaceRule(SpaceId, ruleId);

    Task<SentenceReading> IRuleHolder.ReadRuleSentence(string sentence) =>
        throw new NotSupportedException("A rule for all bots is not written as a sentence yet.");

    Task<TryRulesResponse> IRuleHolder.TryRules(TryRulesRequest sample) =>
        throw new NotSupportedException("Rules for all bots are tried from a bot's Rules section.");

    Task<BotRuleResponse> IRuleHolder.SetRuleForBot(Guid ruleId, bool switchedOn) =>
        throw new NotSupportedException("A rule is switched off for one bot from that bot's Rules section.");

    #endregion

    #region Private Methods

    // The server marks a rule for all bots as inherited, as every bot reads it. Here it is the screen's own rule, with
    // its switch, change and remove.
    private static BotRuleResponse Here(BotRuleResponse rule) => rule with { Inherited = false };

    private async Task<IReadOnlyList<RuleStarter>> ReadExtensionStarters()
    {
        try
        {
            return RuleStarters.From(await api.ListExtensions(SpaceId));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The rules the space's extensions offer could not be read for the {Screen} screen", nameof(RulesViewModel));
            return [];
        }
    }

    // Undo goes straight to the API with the space from when the toast was made. The rule gets a new id, keeps its
    // lock, and is on again for every bot: which bots it was off for went with it.
    private async Task PutBack(BotRuleResponse rule, Guid spaceId)
    {
        var body = new BotRuleBody(rule.Name, rule.Enabled, rule.Checkpoint, rule.Effect, rule.Conditions, rule.Position) { Locked = rule.Locked };

        try
        {
            var saved = await api.CreateSpaceRule(spaceId, body);
            if (open && session.Space?.Id == spaceId && Rules is not null)
            {
                Part.PutBack(Here(saved));
            }
            else
            {
                toasts.Show(RulesSectionViewModel.PutBackAnnouncement(rule), ToastKind.Success);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A rule could not be put back on the {Screen} screen", nameof(RulesViewModel));
            toasts.Show(RulesSectionViewModel.PutBackFailed(Failures.Sentence(exception, "Check that the server is running.")), ToastKind.Error);
        }
    }

    #endregion
}
