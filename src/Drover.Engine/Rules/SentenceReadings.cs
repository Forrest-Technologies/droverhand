namespace Drover.Engine.Rules;

/// <summary>
/// What reading one sentence came to. A problem is a sentence the editor can show. A missing bot is not a problem
/// the caller is told about. A note means the draft is the default because the decision model could not answer.
/// </summary>
public sealed record SentenceReadingOutcome(BotRuleBody? Draft, string? Note, string? Problem, bool BotMissing = false)
{
    public static SentenceReadingOutcome Missing { get; } = new(null, null, null, true);

    public static SentenceReadingOutcome Invalid(string problem) => new(null, null, problem);

    public static SentenceReadingOutcome Unread(BotRuleBody draft) => new(draft, SentenceRuleOffer.CouldNotRead, null);
}

/// <summary>
/// Reads one sentence as a rule: three pick-one questions in one request, and a draft with one judged condition.
/// Nothing here is stored. A sentence that is not one line never reaches the model.
/// </summary>
public static class SentenceReadings
{
    #region Private Fields

    public const string WhenQuestion = "when";

    public const string ThenQuestion = "then";

    public const string AppliesQuestion = "applies";

    public const string BeforeTool = "before_tool";

    public const string BeforeReply = "before_reply";

    public const string Ask = "ask";

    public const string Block = "block";

    public const string Stop = "stop";

    public const string Changing = "changing";

    public const string Every = "every";

    public const string Chosen = "chosen";

    private const string WhenText =
        "When is this rule checked? before_tool: before the bot uses a tool. before_reply: before the bot replies.";

    private const string ThenText =
        "What does the rule do? ask: ask the person. block: hold the bot to the sentence. stop: stop the run.";

    private const string AppliesText =
        "Which tools does it cover? changing: tools that change something. every: every tool. chosen: tools the person will name.";

    private static readonly string[] whenChoices = [BeforeTool, BeforeReply];

    private static readonly string[] thenChoices = [Ask, Block, Stop];

    private static readonly string[] appliesChoices = [Changing, Every, Chosen];

    #endregion

    #region Public Methods

    /// <summary>What is wrong with a sentence that is empty, longer than one condition, or not one line. Null when it can be read.</summary>
    public static string? FindProblem(string? sentence) =>
        string.IsNullOrWhiteSpace(sentence) || sentence.Trim().Length > RuleValidator.MaxValueLength || !OneLine(sentence)
            ? $"Write the rule as one line of up to {RuleValidator.MaxValueLength} characters."
            : null;

    /// <summary>The three questions, in one request. The sentence is the only state, and it is not logged.</summary>
    public static DecisionRequest Request(string sentence) =>
        new(
            new Dictionary<string, string>(StringComparer.Ordinal) { ["sentence"] = sentence },
            [
                new DecisionQuestion(WhenQuestion, WhenText) { Choices = whenChoices },
                new DecisionQuestion(ThenQuestion, ThenText) { Choices = thenChoices },
                new DecisionQuestion(AppliesQuestion, AppliesText) { Choices = appliesChoices },
            ]);

    /// <summary>
    /// The draft for a reading that could not be made: before a tool, ask the person, and only tools that change
    /// something, with the sentence as the one judged condition.
    /// </summary>
    public static BotRuleBody Default(string sentence) => Draft(sentence, BeforeTool, Ask, Changing);

    /// <summary>
    /// The draft for a reading. A reply cannot ask, so a model that says so is read as holding the bot to the
    /// sentence. Chosen tools are left for the person to name.
    /// </summary>
    public static BotRuleBody Draft(string sentence, string when, string then, string applies)
    {
        var checkpoint = when == BeforeReply ? BeforeReply : BeforeTool;
        var effect = checkpoint == BeforeReply && then == Ask ? Block : then is Ask or Stop or Block ? then : Ask;
        List<RuleConditionBody> conditions = [];

        if (checkpoint == BeforeTool)
        {
            if (applies == Chosen)
            {
                conditions.Add(new RuleConditionBody("tool_is") { Tools = [] });
            }
            else if (applies != Every)
            {
                conditions.Add(new RuleConditionBody("tool_kind") { ToolKinds = ["write", "critical"] });
            }
        }

        conditions.Add(new RuleConditionBody("judged") { Statement = sentence });
        var name = sentence.Length <= RuleValidator.MaxNameLength ? sentence : sentence[..RuleValidator.MaxNameLength];
        return new BotRuleBody(name, true, checkpoint, effect, conditions);
    }

    /// <summary>The three choices, or null when any question has no usable answer. A tie keeps the first choice.</summary>
    public static (string When, string Then, string Applies)? Read(DecisionAnswer answer)
    {
        var when = Pick(answer, WhenQuestion, whenChoices);
        var then = Pick(answer, ThenQuestion, thenChoices);
        var applies = Pick(answer, AppliesQuestion, appliesChoices);
        return when is null || then is null || applies is null ? null : (when, then, applies);
    }

    /// <summary>
    /// Asks the decision model with no tenant scope open, and cuts the wait at the deployment's limit. A timeout, a
    /// provider error, or any other failure is no answer: the caller uses the default draft.
    /// </summary>
    public static async Task<DecisionAnswer?> AskModel(
        IDecisionModel client,
        DecisionRequest request,
        int maxSeconds,
        TimeProvider time,
        ILogger logger,
        CancellationToken cancellationToken)
    {
        if (TenantScope.IsOpenInCurrentFlow)
        {
            throw new InvalidOperationException("A sentence was read inside a tenant transaction. Close the scope before the call.");
        }

        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(Math.Max(1, maxSeconds)), time);
        using var linked = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, timeout.Token);

        try
        {
            return await client.Decide(request, linked.Token).WaitAsync(linked.Token);
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            logger.LogInformation("A sentence reading took longer than {Seconds} seconds", maxSeconds);
            return null;
        }
        catch (ModelProviderException failure)
        {
            logger.LogWarning("A sentence reading failed at the provider: {Failure}", failure.Failure);
            return null;
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            logger.LogWarning("A sentence reading failed: {ExceptionType}", exception.GetType().Name);
            return null;
        }
    }

    #endregion

    #region Private Methods

    private static bool OneLine(string sentence) => sentence.All(character => character is not ('\n' or '\r') && !char.IsControl(character));

    private static string? Pick(DecisionAnswer answer, string name, IReadOnlyList<string> choices)
    {
        if (!answer.Answers.TryGetValue(name, out var result))
        {
            return null;
        }

        string? best = null;
        var bestScore = -1d;

        foreach (var choice in choices)
        {
            if (result.Choices.TryGetValue(choice, out var score) && double.IsFinite(score) && score is >= 0 and <= 1 && score > bestScore)
            {
                best = choice;
                bestScore = score;
            }
        }

        return best;
    }

    #endregion
}
