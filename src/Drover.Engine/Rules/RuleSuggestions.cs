namespace Drover.Engine.Rules;

/// <summary>What the screening needs: one accepted person message, and the run it set going.</summary>
public sealed record ScreenRequest(Guid SpaceId, Guid UserId, Guid ThreadId, Guid MessageId, Guid RunId, Guid RootRunId, Guid BotId);

/// <summary>How an answer to a suggestion came out.</summary>
public enum SuggestionAnswerKind
{
    /// <summary>The suggestion now holds what the answer asked for.</summary>
    Answered,

    /// <summary>No such suggestion in this space, or not this person's to answer.</summary>
    NotFound,

    /// <summary>The suggestion can no longer be answered that way; the problem says why.</summary>
    Refused,
}

/// <summary>The answer to an answer: the suggestion as it now stands, or why it was not changed.</summary>
public sealed record SuggestionAnswer(SuggestionAnswerKind Kind, RuleSuggestionResponse? Suggestion, string? Problem)
{
    public static SuggestionAnswer Found(RuleSuggestionResponse suggestion) => new(SuggestionAnswerKind.Answered, suggestion, null);

    public static SuggestionAnswer Missing { get; } = new(SuggestionAnswerKind.NotFound, null, null);

    public static SuggestionAnswer Refused(string problem) => new(SuggestionAnswerKind.Refused, null, problem);
}

/// <summary>
/// Reads a person's own message for a standing instruction about how the bot must act from now on, and, when the
/// space's decision model is sure, stores one suggestion for the person to keep or turn down. The person's sentence
/// is the rule's sentence: the model only picks which one, never what it says. Any doubt, any failure, and anything
/// less than the thresholds stores and shows nothing. The screening asks the decision model with no tenant scope
/// open, and a run never waits for it.
/// </summary>
public sealed partial class RuleSuggestions(
    RunScopes scopes,
    RunEventHub hub,
    FindDecisionModel findDecisionModel,
    IServiceScopeFactory serviceScopes,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time,
    ILogger<RuleSuggestions> logger)
{
    #region Private Fields

    /// <summary>How much of the message is screened at most.</summary>
    public const int MaxMessageCharacters = 4_000;

    /// <summary>How many sentences are considered at most.</summary>
    public const int MaxSentences = 20;

    /// <summary>The most characters a suggested sentence may have, the limit a rule's condition carries.</summary>
    public const int MaxStatementCharacters = RuleValidator.MaxValueLength;

    /// <summary>The message states a standing instruction, not a request about this one task.</summary>
    public const double StandingThreshold = 0.90;

    /// <summary>The one sentence that holds the instruction is picked with at least this confidence.</summary>
    public const double SentenceThreshold = 0.80;

    /// <summary>The sentence makes sense on its own, without the rest of the conversation.</summary>
    public const double SelfContainedThreshold = 0.80;

    /// <summary>The chance that one of the bot's rules already says the same thing, at most.</summary>
    public const double CoveredThreshold = 0.20;

    /// <summary>The pick among the answers to a choice question must beat this, or the answer is unreadable as far as this is concerned.</summary>
    public const double PickThreshold = 0.50;

    private const int MaxRulesInPrompt = 50;

    private const int MaxRulesCharacters = 4_000;

    private const string StandingQuestion = "standing";

    private const string SentenceQuestion = "sentence";

    private const string SelfContainedQuestion = "self_contained";

    private const string CoveredQuestion = "covered";

    private const string WhenQuestion = "when";

    private const string ThenQuestion = "then";

    private const string ScopeQuestion = "scope";

    private const string BeforeTool = "before a tool is used";

    private const string BeforeReply = "before the bot replies";

    private const string AskMe = "ask me first";

    private const string HoldTheBot = "hold the bot to it";

    private const string StopTheRun = "stop the run";

    private const string OnlyChanges = "only tools that change something";

    private const string EveryTool = "every tool";

    private const string BotRemoved = "bot_removed";

    private const string NoLongerEditor = "no_longer_editor";

    private const string JudgedRulesOff = "judged_rules_off";

    private const string BotRemovedSentence = "The bot is gone, so the rule was not added.";

    private const string NoLongerEditorSentence = "Only an owner or an admin of the space can change what this bot may do.";

    private const string AlreadyDeclinedSentence = "This suggestion was declined.";

    private const string AlreadyAddedSentence = "The rule is already added.";

    private static readonly char[] sentenceEnds = ['.', '!', '?', '…'];

    #endregion

    #region Public Methods

    /// <summary>
    /// Screens a person's accepted message in the background, and reports on the run that message started. Nothing
    /// waits on this: the run starts with or without the answer, and nothing is stored unless the model is sure. Any
    /// failure is logged and ends the screening quietly. A message that is only waiting behind another run is not
    /// screened until the run it starts is queued.
    /// </summary>
    public void ScreenLater(Message message, Run run)
    {
        if (message.Role is not MessageRole.User
            || message.ScheduleId is not null
            || message.AuthorUserId is not { } authorId
            || message.Withheld
            || message.ShelvedAt is not null
            || IsCardAnswer(message))
        {
            return;
        }

        var request = new ScreenRequest(message.SpaceId, authorId, message.ThreadId, message.Id, run.Id, run.RootRunId, run.BotId);

        using (ExecutionContext.SuppressFlow())
        {
            _ = Task.Run(async () =>
            {
                try
                {
                    await using var scope = serviceScopes.CreateAsyncScope();
                    await scope.ServiceProvider.GetRequiredService<RuleSuggestions>().Screen(request, CancellationToken.None);
                }
                catch (Exception exception)
                {
                    logger.LogWarning(exception, "The suggestion for message {MessageId} was not made", message.Id);
                }
            });
        }
    }

    /// <summary>Reads one message and, when the model is sure, stores the suggestion it found. Exposed for the tests; the run never waits on it.</summary>
    public async Task Screen(ScreenRequest request, CancellationToken cancellationToken)
    {
        try
        {
            await ScreenCore(request, cancellationToken);
        }
        catch (Exception exception)
        {
            logger.LogWarning(exception, "The suggestion for message {MessageId} was not made", request.MessageId);
        }
    }

    /// <summary>The suggestions the given messages carry for this person, for the message list. Nobody else's are ever returned.</summary>
    public async Task<IReadOnlyDictionary<Guid, RuleSuggestionResponse>> Briefs(
        Guid spaceId,
        IReadOnlyCollection<Guid> messageIds,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (messageIds.Count == 0)
        {
            return new Dictionary<Guid, RuleSuggestionResponse>();
        }

        return await scopes.For(spaceId, userId).Transact(
            async services =>
            {
                var found = await services.GetRequiredService<RuleSuggestionRepository>().ListForMessages(messageIds, userId, cancellationToken);
                return ToBriefs(found);
            },
            cancellationToken);
    }

    /// <summary>
    /// Answers a suggestion. Yes adds the rule through the rule service, with every check a rule saved in the editor
    /// gets, and writes rule.added naming the suggestion; with <paramref name="allBots"/> it adds the rule for every
    /// bot in the space instead, and writes space_rule.added. Only the person the suggestion was made for may answer
    /// it; everyone else gets what a suggestion they do not own looks like: nothing.
    /// </summary>
    public Task<SuggestionAnswer> Answer(
        Guid spaceId,
        Guid userId,
        MembershipRole role,
        Guid suggestionId,
        bool yes,
        bool allBots,
        CancellationToken cancellationToken) =>
        scopes.For(spaceId, userId).Transact(
            async services =>
            {
                var suggestions = services.GetRequiredService<RuleSuggestionRepository>();
                var suggestion = await suggestions.GetForUpdate(suggestionId, cancellationToken);

                if (suggestion is null || suggestion.UserId != userId)
                {
                    return SuggestionAnswer.Missing;
                }

                if (suggestion.Status is RuleSuggestionStatus.Added)
                {
                    return yes ? SuggestionAnswer.Found(ToResponse(suggestion)) : SuggestionAnswer.Refused(AlreadyAddedSentence);
                }

                if (suggestion.Status is RuleSuggestionStatus.Declined && !yes)
                {
                    return SuggestionAnswer.Refused(AlreadyDeclinedSentence);
                }

                if (suggestion.Status is RuleSuggestionStatus.Closed)
                {
                    return SuggestionAnswer.Refused(ClosedSentence(suggestion.ClosedReason));
                }

                // From here the suggestion is waiting, or it was declined and now gets its second chance. Either way
                // adding is only possible while the bot, the person's right to edit its rules, and the server's
                // willingness to check sentence rules all still hold.
                var bot = await services.GetRequiredService<BotRepository>().FindBot(suggestion.BotId, cancellationToken);

                if (bot is not { Status: not BotStatus.Removed })
                {
                    return ClosedNow(suggestion, BotRemoved, BotRemovedSentence);
                }

                if (role is not (MembershipRole.Owner or MembershipRole.Admin))
                {
                    return ClosedNow(suggestion, NoLongerEditor, NoLongerEditorSentence);
                }

                if (!services.GetRequiredService<PolicyService>().Deployment.AllowJudgedRules)
                {
                    return ClosedNow(suggestion, JudgedRulesOff, JudgedRules.TurnedOff);
                }

                if (!yes)
                {
                    suggestion.Status = RuleSuggestionStatus.Declined;
                    suggestion.DecidedAt = time.GetUtcNow();
                    return SuggestionAnswer.Found(ToResponse(suggestion));
                }

                var rules = services.GetRequiredService<RuleService>();
                var change = allBots
                    ? await rules.CreateSpaceRule(Body(suggestion), userId, suggestion.Id, cancellationToken)
                    : await rules.CreateFromSuggestion(suggestion.BotId, Body(suggestion), userId, suggestion.Id, cancellationToken);

                if (change.Rule is null)
                {
                    return SuggestionAnswer.Refused(change.Problem ?? "The rule could not be saved.");
                }

                suggestion.Status = RuleSuggestionStatus.Added;
                suggestion.RuleId = change.Rule.Rule.Id;
                suggestion.ForAllBots = allBots;
                suggestion.DecidedAt = time.GetUtcNow();
                return SuggestionAnswer.Found(ToResponse(suggestion));
            },
            cancellationToken);

    #endregion

    #region Private Methods

    private async Task ScreenCore(ScreenRequest request, CancellationToken cancellationToken)
    {
        var gate = await scopes.For(request.SpaceId, request.UserId).Transact(
            async services =>
            {
                var thread = await services.GetRequiredService<ThreadRepository>().FindThread(request.ThreadId, cancellationToken);

                if (thread is null)
                {
                    return null;
                }

                var message = await services.GetRequiredService<MessageRepository>().FindMessage(request.MessageId, cancellationToken);

                if (message is not { Role: MessageRole.User, ScheduleId: null, Withheld: false, ShelvedAt: null, DeletedAt: null }
                    || message.AuthorUserId != request.UserId
                    || message.ThreadId != thread.Id
                    || IsCardAnswer(message))
                {
                    return null;
                }

                var bot = await services.GetRequiredService<BotRepository>().FindBot(request.BotId, cancellationToken);

                if (bot is not { Status: not BotStatus.Removed, SuggestRules: true })
                {
                    return null;
                }

                if (await services.GetRequiredService<AccountRepository>().FindRole(request.SpaceId, request.UserId, cancellationToken)
                    is not (MembershipRole.Owner or MembershipRole.Admin))
                {
                    return null;
                }

                if (!services.GetRequiredService<PolicyService>().Deployment.AllowJudgedRules)
                {
                    return null;
                }

                var suggestions = services.GetRequiredService<RuleSuggestionRepository>();

                if (await suggestions.AnyWaiting(thread.Id, cancellationToken))
                {
                    return null;
                }

                // Redact the whole message first: a multi-line secret is one match, and nothing is cut before it
                // is scrubbed. The sentences and the message the model sees are the redacted text.
                var text = new Redactor([]).Redact(Text(message));

                if (text.Length > MaxMessageCharacters)
                {
                    text = text[..MaxMessageCharacters];
                }

                var sentences = SplitSentences(text);

                if (sentences.Count == 0)
                {
                    return null;
                }

                // Every sentence already declined means there is nothing new to ask. A mix still sends every sentence,
                // and a pick of one that was declined is dropped after the call.
                var keys = sentences.Select(StatementKey).ToList();
                var declined = (await suggestions.DeclinedKeys(request.BotId, keys, cancellationToken)).ToHashSet(StringComparer.Ordinal);

                if (sentences.All(sentence => declined.Contains(StatementKey(sentence))))
                {
                    return null;
                }

                var rules = await services.GetRequiredService<BotRuleRepository>().ListRulesAlongPath(request.BotId, cancellationToken);
                var policy = await services.GetRequiredService<PolicyService>().GetEffective(request.SpaceId, cancellationToken);
                return new Gate(text, RuleLines(rules), sentences, declined, policy);
            },
            cancellationToken);

        if (gate is null)
        {
            return;
        }

        var model = await findDecisionModel(request.SpaceId, request.UserId, cancellationToken);

        if (model is null)
        {
            return;
        }

        var outcome = await Ask(model, gate, cancellationToken);

        if (outcome is null)
        {
            return;
        }

        IReadOnlyList<RunEvent>? stored = null;

        // The model was asked and answered: the call is on the run whatever became of the suggestion. It gets its
        // own transaction, so the race for the conversation's one waiting slot cannot take it back out.
        await scopes.For(request.SpaceId, request.UserId).Transact(
            services =>
            {
                services.GetRequiredService<RunRepository>().Add(Usage(outcome.Value, request));
                return Task.CompletedTask;
            },
            cancellationToken);

        try
        {
            await scopes.For(request.SpaceId, request.UserId).Transact(
                async services =>
                {
                    if (outcome.Value.Decision is not { } decision)
                    {
                        return;
                    }

                    // The run tree's root is locked before anything that points at the thread is written: run first,
                    // thread second, the order a worker ends a run in. Storing the card first would hold the thread
                    // row while waiting for the run, and a run ending at that moment would deadlock with it.
                    if (await services.GetRequiredService<RunRepository>().GetRunForUpdate(request.RootRunId, cancellationToken) is null)
                    {
                        return;
                    }

                    var suggestions = services.GetRequiredService<RuleSuggestionRepository>();

                    // Another message may have earned one while the model was answering; its card waits its turn.
                    if (await suggestions.AnyWaiting(request.ThreadId, cancellationToken))
                    {
                        return;
                    }

                    // A declined sentence stays in the choices, so the model can still name it. That pick stores nothing.
                    if (gate.Declined.Contains(decision.StatementKey))
                    {
                        return;
                    }

                    var thread = await services.GetRequiredService<ThreadRepository>().FindThread(request.ThreadId, cancellationToken);

                    if (thread is null)
                    {
                        return;
                    }

                    var current = await services.GetRequiredService<MessageRepository>().FindMessage(request.MessageId, cancellationToken);

                    if (current is not { DeletedAt: null, Withheld: false, ShelvedAt: null })
                    {
                        return;
                    }

                    var suggestion = new RuleSuggestion
                    {
                        SpaceId = request.SpaceId,
                        AudienceUserId = thread.AudienceUserId,
                        ThreadId = thread.Id,
                        MessageId = request.MessageId,
                        BotId = request.BotId,
                        UserId = request.UserId,
                        Statement = decision.Statement,
                        StatementKey = decision.StatementKey,
                        Checkpoint = decision.Checkpoint,
                        Effect = decision.Effect,
                        ToolScope = decision.ToolScope,
                        CreatedAt = time.GetUtcNow(),
                    };
                    suggestions.Add(suggestion);
                    stored = await services.GetRequiredService<RunEventRepository>().Append(
                        request.RootRunId,
                        thread,
                        [RunEventWriter.Event(request.RunId, RunEventTypes.RuleSuggested, new RuleSuggested(suggestion.Id, suggestion.MessageId))],
                        cancellationToken);
                },
                cancellationToken);
        }
        catch (Exception exception) when (TenantErrors.IsUniqueViolation(exception))
        {
            // The unique index kept two answers from both storing a card for one conversation; the other one stands.
            logger.LogDebug("The suggestion for message {MessageId} was not stored: {Reason}", request.MessageId, exception.Message);
            return;
        }

        if (stored is { } events)
        {
            hub.Publish(request.RootRunId, events);
        }
    }

    private async Task<Outcome?> Ask(SpaceDecisionModel model, Gate gate, CancellationToken cancellationToken)
    {
        Func<string, string> redact = new Redactor([]).Redact;
        Dictionary<string, string> state = new(StringComparer.Ordinal)
        {
            ["message"] = gate.Text,
            ["rules"] = redact(gate.Rules),
            ["sentences"] = Numbered(gate.Sentences),
        };
        var request = new DecisionRequest(
            state,
            [
                new DecisionQuestion(StandingQuestion, "Read \"message\". Does it state a standing instruction about how the bot must act from now on, rather than a request about this one task?"),
                new DecisionQuestion(SentenceQuestion, "Which numbered sentence in \"sentences\" states the standing instruction? Answer with its key, such as s1.")
                {
                    Choices = SentenceKeys(gate.Sentences.Count),
                },
                new DecisionQuestion(SelfContainedQuestion, "Does the sentence you chose make sense on its own, without the rest of \"message\" or the conversation it came from?"),
                new DecisionQuestion(CoveredQuestion, "Do any of the rules in \"rules\" already say the same thing as the sentence you chose? Answer yes only if one of them does."),
                new DecisionQuestion(WhenQuestion, "When must the bot follow the sentence you chose?")
                {
                    Choices = [BeforeTool, BeforeReply],
                },
                new DecisionQuestion(ThenQuestion, "What must the bot do when the sentence you chose applies?")
                {
                    Choices = [AskMe, HoldTheBot, StopTheRun],
                },
                new DecisionQuestion(ScopeQuestion, "Which tools does the sentence you chose cover?")
                {
                    Choices = [OnlyChanges, EveryTool],
                },
            ]);
        DecisionAnswer? answer;

        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(Math.Max(1, deployment.Value.Rules.MaxJudgedRuleSeconds)), time);
            using var linked = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, timeout.Token);
            using var outbound = OutboundAttempt.Begin(gate.Policy);
            answer = await model.Client.Decide(request, linked.Token).WaitAsync(linked.Token);
        }
        catch (Exception exception) when (exception is not OperationCanceledException || !cancellationToken.IsCancellationRequested)
        {
            logger.LogInformation("The suggestion check was not made: {Reason}", exception.GetType().Name);
            return null;
        }

        // The tokens the answer cost are recorded whether or not what it said passes the thresholds.
        var parts = Read(answer, gate.Sentences);

        if (parts is null)
        {
            logger.LogInformation("The suggestion check was not sure enough");
            return new Outcome(null, answer.InputTokens, model);
        }

        return new Outcome(new Decision(parts.Value.Statement, StatementKey(parts.Value.Statement), parts.Value.Checkpoint, parts.Value.Effect, parts.Value.Scope, answer.InputTokens, model), answer.InputTokens, model);
    }

    // The thresholds, read in one place. Anything unreadable, missing, or under the line is no suggestion.
    private static (string Statement, RuleCheckpoint Checkpoint, RuleEffect Effect, RuleSuggestionScope? Scope)? Read(
        DecisionAnswer? answer,
        IReadOnlyList<string> sentences)
    {
        if (answer is null)
        {
            return null;
        }

        if (Yes(answer, StandingQuestion) is not { } standing || standing < StandingThreshold)
        {
            return null;
        }

        // The model names a key such as s1. A sentence a secret was found in carries the redaction mark, so it is
        // not the person's own words and is never stored.
        if (Pick(answer, SentenceQuestion) is not { } picked
            || SentenceAt(sentences, picked) is not { } statement
            || statement.Contains(Redactor.Mark, StringComparison.Ordinal)
            || Probability(answer, SentenceQuestion, picked) is not { } pickedAt
            || pickedAt < SentenceThreshold)
        {
            return null;
        }

        if (Yes(answer, SelfContainedQuestion) is not { } contained || contained < SelfContainedThreshold)
        {
            return null;
        }

        if (Yes(answer, CoveredQuestion) is not { } covered || covered > CoveredThreshold)
        {
            return null;
        }

        var when = Pick(answer, WhenQuestion);

        if (when is null || when is not (BeforeTool or BeforeReply))
        {
            return null;
        }

        var checkpoint = when == BeforeTool ? RuleCheckpoint.BeforeTool : RuleCheckpoint.BeforeReply;
        var effect = Pick(answer, ThenQuestion) switch
        {
            AskMe => RuleEffect.Ask,
            HoldTheBot => RuleEffect.Block,
            StopTheRun => RuleEffect.Stop,
            _ => (RuleEffect?)null,
        };

        if (effect is not { } effectValue || (checkpoint is RuleCheckpoint.BeforeReply && effectValue is RuleEffect.Ask))
        {
            return null;
        }

        RuleSuggestionScope? scope = null;

        if (checkpoint is RuleCheckpoint.BeforeTool)
        {
            scope = Pick(answer, ScopeQuestion) switch
            {
                OnlyChanges => RuleSuggestionScope.Changes,
                EveryTool => RuleSuggestionScope.All,
                _ => null,
            };

            if (scope is null)
            {
                return null;
            }
        }

        return (statement, checkpoint, effectValue, scope);
    }

    private static double? Yes(DecisionAnswer answer, string question) =>
        answer.Answers.TryGetValue(question, out var result) && result.Yes is { } yes && double.IsFinite(yes) ? yes : null;

    private static double? Probability(DecisionAnswer answer, string question, string choice) =>
        answer.Answers.TryGetValue(question, out var result) && result.Choices.TryGetValue(choice, out var probability) && double.IsFinite(probability) ? probability : null;

    private static string? Pick(DecisionAnswer answer, string question) =>
        answer.Answers.TryGetValue(question, out var result) && result.Choices is { Count: > 0 } choices
        && choices.OrderByDescending(choice => choice.Value).First() is { } top
        && double.IsFinite(top.Value) && top.Value > PickThreshold
            ? top.Key
            : null;

    private static string StatementKey(string statement) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(statement.Trim().ToLowerInvariant())));

    // The person's own typed text, and only that: no file, picture, tool result, note, or a schedule's words.
    private static string Text(Message message) =>
        string.Join('\n', message.Parts.OfType<TextPart>().Select(part => part.Text)).Trim();

    /// <summary>
    /// The message's sentences, in order, at most <see cref="MaxSentences"/> of them, each within the condition
    /// text limit. A longer message is read on its first <see cref="MaxMessageCharacters"/> characters.
    /// </summary>
    public static IReadOnlyList<string> SplitSentences(string text)
    {
        var input = text.Length > MaxMessageCharacters ? text[..MaxMessageCharacters] : text;
        List<string> sentences = [];
        var current = new StringBuilder();
        var boundary = false;

        foreach (var character in input)
        {
            if (sentences.Count >= MaxSentences)
            {
                break;
            }

            if (character is '\n' or '\r')
            {
                Flush(current, sentences);
                boundary = false;
                continue;
            }

            if (boundary && char.IsWhiteSpace(character))
            {
                Flush(current, sentences);
                boundary = false;
                continue;
            }

            current.Append(character);
            boundary = sentenceEnds.Contains(character);
        }

        Flush(current, sentences);
        return [.. sentences.Distinct(StringComparer.Ordinal)];

        static void Flush(StringBuilder builder, List<string> sentences)
        {
            var sentence = StripListMarker(builder.ToString().Trim());
            builder.Clear();

            if (sentence.Length > 0 && sentence.Length <= MaxStatementCharacters && sentences.Count < MaxSentences)
            {
                sentences.Add(sentence);
            }
        }
    }

    private static string StripListMarker(string sentence)
    {
        var rest = sentence;

        while (rest.Length > 1 && "-*•–—".Contains(rest[0]))
        {
            rest = rest[1..].TrimStart();
        }

        var marker = 0;

        while (marker < rest.Length && char.IsAsciiDigit(rest[marker]))
        {
            marker++;
        }

        return marker > 0 && marker < rest.Length && rest[marker] is '.' or ')' ? rest[(marker + 1)..].TrimStart() : rest;
    }

    private static string RuleLines(IReadOnlyList<InheritedRule> rules)
    {
        var builder = new StringBuilder();
        var lines = 0;

        // A rule for all bots switched off for this bot does not hold it, so it is not offered as one it already follows.
        foreach (var found in rules)
        {
            if (!found.Rule.Enabled || found.OffHere)
            {
                continue;
            }

            if (lines >= MaxRulesInPrompt || builder.Length >= MaxRulesCharacters)
            {
                break;
            }

            var statement = found.Rule.Conditions.FirstOrDefault(condition => condition.Kind is RuleConditionKind.Judged)?.Statement;
            var line = statement is null ? $"- {found.Rule.Name}" : $"- {found.Rule.Name}: {statement}";
            builder.AppendLine(line);
            lines++;
        }

        return builder.ToString();
    }

    private static BotRuleBody Body(RuleSuggestion suggestion) =>
        new(
            Truncate(suggestion.Statement, RuleValidator.MaxNameLength),
            true,
            Words.Of(suggestion.Checkpoint),
            Words.Of(suggestion.Effect),
            [.. Conditions(suggestion)]);

    private static IEnumerable<RuleConditionBody> Conditions(RuleSuggestion suggestion)
    {
        if (suggestion.Checkpoint is RuleCheckpoint.BeforeTool && suggestion.ToolScope is RuleSuggestionScope.Changes)
        {
            yield return new RuleConditionBody("tool_kind") { ToolKinds = ["write", "critical"] };
        }

        yield return new RuleConditionBody("judged") { Statement = suggestion.Statement };
    }

    private static string Truncate(string statement, int maximum) =>
        statement.Length <= maximum ? statement : $"{statement[..(maximum - 3)].TrimEnd()}...";

    /// <summary>One suggestion per message, for the message list. Two rows for a message cannot happen; if one ever did, the newest wins.</summary>
    internal static IReadOnlyDictionary<Guid, RuleSuggestionResponse> ToBriefs(IReadOnlyList<RuleSuggestion> found) =>
        found
            .GroupBy(suggestion => suggestion.MessageId)
            .ToDictionary(
                group => group.Key,
                group => ToResponse(group.OrderByDescending(suggestion => suggestion.CreatedAt).First()));

    internal static RuleSuggestionResponse ToResponse(RuleSuggestion suggestion) =>
        new(
            suggestion.Id,
            suggestion.MessageId,
            suggestion.BotId,
            suggestion.Statement,
            RuleSuggestionWords.WhatItDoes(suggestion.Checkpoint, suggestion.Effect, suggestion.ToolScope),
            Words.Of(suggestion.Status),
            suggestion.RuleId,
            suggestion.ClosedReason)
        {
            AllBots = suggestion.ForAllBots,
        };

    private SuggestionAnswer ClosedNow(RuleSuggestion suggestion, string reason, string problem)
    {
        suggestion.Status = RuleSuggestionStatus.Closed;
        suggestion.ClosedReason = reason;
        suggestion.DecidedAt = time.GetUtcNow();
        return SuggestionAnswer.Refused(problem);
    }

    private UsageRecord Usage(Outcome outcome, ScreenRequest request) =>
        new()
        {
            RunId = request.RunId,
            RootRunId = request.RootRunId,
            BotId = request.BotId,
            ModelConnectionId = null,
            Model = outcome.Model.Model,
            InputTokens = outcome.InputTokens,
            OutputTokens = 0,
            Cost = RunGovernor.Cost(new ToolModelUsage(null, outcome.Model.Model, outcome.Model.Pricing, outcome.InputTokens, 0)),
            Currency = outcome.Model.Pricing.Currency,
            CreatedAt = time.GetUtcNow(),
        };

    private static string ClosedSentence(string? reason) => reason switch
    {
        BotRemoved => BotRemovedSentence,
        NoLongerEditor => NoLongerEditorSentence,
        JudgedRulesOff => JudgedRules.TurnedOff,
        _ => "This suggestion can no longer be added.",
    };

    /// <summary>The sentences as <c>s1</c>, <c>s2</c>, and so on. The sentences arrive already redacted, so the keys name redacted text.</summary>
    private static string Numbered(IReadOnlyList<string> sentences)
    {
        var builder = new StringBuilder();

        for (var index = 0; index < sentences.Count; index++)
        {
            builder.AppendLine($"s{index + 1}. {sentences[index]}");
        }

        return builder.ToString().TrimEnd();
    }

    private static List<string> SentenceKeys(int count)
    {
        List<string> keys = [];

        for (var index = 1; index <= count; index++)
        {
            keys.Add($"s{index}");
        }

        return keys;
    }

    /// <summary><c>s1</c> is the first sentence. Anything else is not a sentence of this message.</summary>
    private static string? SentenceAt(IReadOnlyList<string> sentences, string key)
    {
        if (key.Length < 2 || key[0] != 's' || !int.TryParse(key.AsSpan(1), out var number))
        {
            return null;
        }

        var index = number - 1;
        return (uint)index < (uint)sentences.Count ? sentences[index] : null;
    }

    private static bool IsCardAnswer(Message message) => message.Parts.Any(part => part is AnswerPart);

    #endregion

    #region Nested Types

    private sealed record Gate(
        string Text,
        string Rules,
        IReadOnlyList<string> Sentences,
        IReadOnlySet<string> Declined,
        EffectivePolicy Policy);

    private sealed record Decision(string Statement, string StatementKey, RuleCheckpoint Checkpoint, RuleEffect Effect, RuleSuggestionScope? ToolScope, long InputTokens, SpaceDecisionModel Model);

    private readonly record struct Outcome(Decision? Decision, long InputTokens, SpaceDecisionModel Model);

    #endregion
}
