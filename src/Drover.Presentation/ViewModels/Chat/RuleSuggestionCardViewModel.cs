namespace Drover.Presentation.ViewModels.Chat;

/// <summary>Where a suggested rule stands on its card.</summary>
public enum RuleSuggestionPhase
{
    /// <summary>The person has not answered. Yes and No are both offered.</summary>
    Waiting,

    /// <summary>The answer is on its way. Both buttons are disabled.</summary>
    Adding,

    /// <summary>The rule was not saved. The buttons are back, with the reason.</summary>
    CouldNotAdd,

    /// <summary>The person kept the rule.</summary>
    Added,

    /// <summary>The person left the rule unadded, and can still add it.</summary>
    NotAdded,

    /// <summary>The suggestion can no longer be answered.</summary>
    Closed,
}

/// <summary>
/// The card under a person's own message when DroverHand offers to keep one sentence as a rule. It is made from the
/// suggestion the message carries, and kept current from the answer route. A sample calls no server.
/// </summary>
public sealed class RuleSuggestionCardViewModel : ObservableObject
{
    #region Private Fields

    /// <summary>What the card says while the answer is on its way.</summary>
    public const string AddingCaption = "Adding the rule.";

    /// <summary>The line a kept rule collapses to.</summary>
    public const string AddedLine = "Rule added";

    /// <summary>The settled line when the rule was added for every bot in the space.</summary>
    public const string AddedForAllLine = "Rule added for all bots";

    /// <summary>The title over the choice of whose rule it becomes.</summary>
    public const string ForLabel = "Add it for";

    public const string ForBot = "bot";

    public const string ForAll = "all";

    /// <summary>The line a rule that was not kept collapses to.</summary>
    public const string NotAddedLine = "Rule not added";

    /// <summary>The server's code when the bot is gone.</summary>
    public const string BotRemoved = "bot_removed";

    /// <summary>The server's code when the person may no longer change the bot.</summary>
    public const string NoLongerEditor = "no_longer_editor";

    /// <summary>The server's code when rules written as a sentence are turned off.</summary>
    public const string JudgedRulesOff = "judged_rules_off";

    /// <summary>What a closed suggestion says when the bot is gone.</summary>
    public const string BotRemovedSentence = "The bot is gone, so the rule was not added.";

    /// <summary>What a closed suggestion says when the person may no longer change the bot.</summary>
    public const string NoLongerEditorSentence =
        "Only an owner or an admin of the space can change what this bot may do.";

    /// <summary>What a closed suggestion says when rules written as a sentence are turned off.</summary>
    public const string JudgedRulesOffSentence =
        "Rules written as a sentence are turned off on this server (deployment rule AllowJudgedRules).";

    /// <summary>What a closed suggestion says when the server gave no known reason.</summary>
    public const string ClosedFallback = "The rule could not be added.";

    private readonly DroverApi? api;

    private readonly ILogger logger = Microsoft.Extensions.Logging.Abstractions.NullLogger.Instance;

    private readonly Guid spaceId;

    private readonly Guid suggestionId;

    private readonly Guid botId;

    private RuleSuggestionPhase phase;

    private string? problem;

    private string? why;

    private bool suggestionsOff;

    private string? announcement;

    private bool forAllBots;

    private bool addedForAll;

    private IReadOnlyList<SegmentOption<string>>? forChoices;

    #endregion

    #region Constructors

    public RuleSuggestionCardViewModel(
        DroverApi api, Guid spaceId, RuleSuggestionResponse suggestion, string botName, ILogger logger)
    {
        this.api = api;
        this.logger = logger;
        this.spaceId = spaceId;
        suggestionId = suggestion.Id;
        botId = suggestion.BotId;
        Sentence = suggestion.Sentence;
        WhatItDoes = suggestion.WhatItDoes;
        BotName = botName;
        ApplyStored(suggestion);
    }

    private RuleSuggestionCardViewModel(
        RuleSuggestionPhase phase,
        string botName,
        string sentence,
        string whatItDoes,
        string? problem,
        string? why,
        bool suggestionsOff)
    {
        this.phase = phase;
        BotName = botName;
        Sentence = sentence;
        WhatItDoes = whatItDoes;
        this.problem = problem;
        this.why = why;
        this.suggestionsOff = suggestionsOff;
    }

    #endregion

    #region Properties

    public string BotName { get; }

    /// <summary>The person's sentence, word for word, without quotes.</summary>
    public string Sentence { get; }

    /// <summary>What the rule would do, in the same words the editor uses.</summary>
    public string WhatItDoes { get; }

    public RuleSuggestionPhase Phase => phase;

    public string Header => forAllBots ? "Add this as a rule for all bots?" : $"Add this as a rule for {BotName}?";

    /// <summary>Whose rule it becomes: this bot's alone, or every bot's in the space.</summary>
    public IReadOnlyList<SegmentOption<string>> ForChoices => forChoices ??= [new(ForBot, BotName), new(ForAll, "All bots")];

    public string ForChoice => forAllBots ? ForAll : ForBot;

    /// <summary>The sentence in quotes, as the card draws it. Plain text, never markdown.</summary>
    public string QuotedSentence => $"\"{Sentence}\"";

    public string Caption => phase == RuleSuggestionPhase.Adding ? AddingCaption : WhatItDoes;

    public string Line => phase == RuleSuggestionPhase.Added ? addedForAll ? AddedForAllLine : AddedLine : NotAddedLine;

    public bool ShowsButtons =>
        phase is RuleSuggestionPhase.Waiting or RuleSuggestionPhase.Adding or RuleSuggestionPhase.CouldNotAdd;

    /// <summary>Yes is the one primary action while the person can still answer.</summary>
    public bool YesIsPrimary => phase is RuleSuggestionPhase.Waiting or RuleSuggestionPhase.CouldNotAdd;

    public bool ButtonsEnabled => phase is not RuleSuggestionPhase.Adding;

    /// <summary>Why the rule was not saved, while the buttons are back.</summary>
    public string? Problem => phase == RuleSuggestionPhase.CouldNotAdd ? problem : null;

    /// <summary>Why suggestions could not be turned off, while the rule stays unadded.</summary>
    public string? StopProblem => phase == RuleSuggestionPhase.NotAdded && !suggestionsOff ? problem : null;

    /// <summary>Why a closed suggestion can no longer be answered.</summary>
    public string? Why => phase == RuleSuggestionPhase.Closed ? why : null;

    public bool ShowsAddAfterAll => phase == RuleSuggestionPhase.NotAdded && !suggestionsOff;

    public bool ShowsStop => phase == RuleSuggestionPhase.NotAdded && !suggestionsOff;

    public bool ShowsWhatItDoes =>
        phase == RuleSuggestionPhase.Added || (phase == RuleSuggestionPhase.NotAdded && !suggestionsOff);

    /// <summary>Where the bot's rules open, for a rule that was added.</summary>
    public string RulesAddress => addedForAll ? Addresses.Rules : Addresses.BotRules(botId);

    public string OpenRules => addedForAll ? "Open the rules for all bots" : $"Open in {BotName}'s rules";

    public string AddAfterAllLabel => "Add it after all";

    public string StopLabel => $"Stop suggesting rules for {BotName}";

    /// <summary>The one line after suggestions are turned off for the bot. Null until then.</summary>
    public string? StoppedLine => suggestionsOff ? $"DroverHand will not suggest rules for {BotName}." : null;

    /// <summary>The new state, said once. Cleared by <see cref="Heard"/>.</summary>
    public string? Announcement => announcement;

    #endregion

    #region Public Methods

    /// <summary>
    /// A gallery sample. Presses change the card and call no server. Every name and sentence is a sample.
    /// </summary>
    public static RuleSuggestionCardViewModel Sample(
        RuleSuggestionPhase phase,
        string botName,
        string sentence,
        string whatItDoes,
        string? problem = null,
        string? why = null,
        bool suggestionsOff = false,
        bool forAllBots = false) =>
        new(phase, botName, sentence, whatItDoes, problem, why, suggestionsOff)
        {
            forAllBots = forAllBots,
            addedForAll = forAllBots && phase == RuleSuggestionPhase.Added,
        };

    /// <summary>
    /// Shows a suggestion the server stored. A cached message cannot reverse a decision or replace an answer
    /// that is on its way. A stored read is not announced.
    /// </summary>
    public void ApplyStored(RuleSuggestionResponse suggestion)
    {
        var next = PhaseOf(suggestion.Status);

        if (phase == RuleSuggestionPhase.Adding
            || (next == RuleSuggestionPhase.Waiting && phase != RuleSuggestionPhase.Waiting)
            || (phase == RuleSuggestionPhase.Added && next == RuleSuggestionPhase.NotAdded))
        {
            return;
        }

        var closedWhy = next == RuleSuggestionPhase.Closed ? ClosedWhy(suggestion.ClosedReason) : null;
        var forAll = suggestion.AllBots && next == RuleSuggestionPhase.Added;

        if (next == phase && problem is null && why == closedWhy && !suggestionsOff && forAll == addedForAll)
        {
            return;
        }

        phase = next;
        addedForAll = forAll;
        problem = null;
        why = closedWhy;

        if (next != RuleSuggestionPhase.NotAdded)
        {
            suggestionsOff = false;
        }

        Changed();
    }

    /// <summary>Chooses whose rule it becomes. Only while the person can still answer.</summary>
    public void ChooseFor(string choice)
    {
        if (!ButtonsEnabled || forAllBots == (choice == ForAll))
        {
            return;
        }

        forAllBots = choice == ForAll;
        Changed();
    }

    /// <summary>The announcement was said. It is not said again.</summary>
    public void Heard() => announcement = null;

    public Task Yes() => Answer(yes: true);

    public Task No() => Answer(yes: false);

    /// <summary>Adds a rule the person had left unadded.</summary>
    public Task AddAfterAll() => Answer(yes: true);

    /// <summary>Turns suggestions off for this bot, and says so in one line.</summary>
    public async Task StopSuggesting()
    {
        if (api is null)
        {
            suggestionsOff = true;
            announcement = StoppedLine;
            Changed();
            return;
        }

        try
        {
            await api.UpdateBotDefinition(
                spaceId,
                botId,
                new UpdateBotRequest(
                    null, null, null, null, null, null, null, null, null, null, null, null, null,
                    SuggestRules: false));
            suggestionsOff = true;
            announcement = StoppedLine;
            Changed();
        }
        catch (OperationCanceledException canceled)
        {
            logger.LogDebug(canceled, "The person left while suggestions were being turned off for bot {BotId}", botId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "Suggestions could not be turned off for bot {BotId}", botId);
            problem = Failures.Sentence(exception);
            announcement = problem;
            Changed();
        }
    }

    #endregion

    #region Private Methods

    private async Task Answer(bool yes)
    {
        if (api is null)
        {
            phase = yes ? RuleSuggestionPhase.Added : RuleSuggestionPhase.NotAdded;
            addedForAll = yes && forAllBots;
            suggestionsOff = false;
            problem = null;
            why = null;
            announcement = Line;
            Changed();
            return;
        }

        if (phase == RuleSuggestionPhase.Adding)
        {
            return;
        }

        var before = phase;
        phase = RuleSuggestionPhase.Adding;
        problem = null;
        announcement = null;
        Changed();

        try
        {
            ApplyAnswer(await api.AnswerRuleSuggestion(spaceId, suggestionId, yes, yes && forAllBots));
        }
        catch (OperationCanceledException canceled)
        {
            logger.LogDebug(canceled, "The person left while a suggested rule was being added");
            phase = before;
            Changed();
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A suggested rule could not be answered");
            var sentence = Failures.Sentence(exception);

            if (IsClosed(sentence))
            {
                phase = RuleSuggestionPhase.Closed;
                why = sentence;
                problem = null;
                announcement = NotAddedLine;
            }
            else
            {
                phase = RuleSuggestionPhase.CouldNotAdd;
                problem = sentence;
                why = null;
                announcement = sentence;
            }

            Changed();
        }
    }

    // The server says whom the rule went to, so a yes on a suggestion already added keeps what it was added for.
    private void ApplyAnswer(RuleSuggestionResponse response)
    {
        phase = PhaseOf(response.Status);
        addedForAll = response.AllBots && phase == RuleSuggestionPhase.Added;
        problem = null;
        why = phase == RuleSuggestionPhase.Closed ? ClosedWhy(response.ClosedReason) : null;
        suggestionsOff = false;
        announcement = Line;
        Changed();
    }

    private static RuleSuggestionPhase PhaseOf(string status) => status switch
    {
        "added" => RuleSuggestionPhase.Added,
        "declined" => RuleSuggestionPhase.NotAdded,
        "closed" => RuleSuggestionPhase.Closed,
        _ => RuleSuggestionPhase.Waiting,
    };

    private static string ClosedWhy(string? reason) => reason switch
    {
        BotRemoved => BotRemovedSentence,
        NoLongerEditor => NoLongerEditorSentence,
        JudgedRulesOff => JudgedRulesOffSentence,
        _ => ClosedFallback,
    };

    private static bool IsClosed(string sentence) =>
        sentence == BotRemovedSentence || sentence == NoLongerEditorSentence || sentence == JudgedRulesOffSentence;

    private void Changed() => OnPropertyChanged(string.Empty);

    #endregion
}
