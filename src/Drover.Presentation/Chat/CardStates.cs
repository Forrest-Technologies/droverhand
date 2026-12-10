namespace Drover.Ui.Chat;

public enum CardState
{
    Waiting,
    Sending,
    Answered,
    AnsweredElsewhere,
    AnsweredBySomeoneElse,
    Closed,
    Expired,
    Skipped,
    Failed,
    ReadOnly,
    NotShown,
}

public sealed record CardReader(Guid UserId, bool ReadOnly, bool IsShared, Func<Guid, string?>? NameOf = null);

public sealed record CardStatus(CardState State, string? Note = null, CardAnswer? Answer = null);

/// <summary>Determines a stored card's state from the visible conversation and who is reading it.</summary>
public static class CardStates
{
    #region Private Fields

    public const string Waiting = "Waiting for you";

    public const string Sending = "Sending your answer.";

    public const string AnsweredElsewhere = "Answered on another device.";

    public const string Closed = "Closed. The conversation went on.";

    public const string Expired = "Expired. The run ended before an answer.";

    public const string Skipped = "You skipped this question.";

    public const string NotShown = "This version of DroverHand cannot show this card. Answer by writing a message.";

    #endregion

    #region Public Methods

    public static string Failed(string reason) => $"DroverHand could not send your answer. {reason}";

    /// <summary>Processes the visible conversation from newest to oldest, keeping newer answers as it goes.</summary>
    internal static void Apply(List<ChatMessage> messages, IReadOnlyDictionary<string, MessageView> source, CardReader? reader)
    {
        var hasCards = false;
        foreach (var message in messages)
        {
            foreach (var tool in message.Tools)
            {
                if (tool.Card is not null)
                {
                    hasCards = true;
                    break;
                }
            }

            if (hasCards)
            {
                break;
            }
        }

        if (!hasCards)
        {
            return;
        }

        var cardRuns = CardRuns(messages);
        Dictionary<Guid, CardAnswer> answers = [];
        List<IReadOnlyList<Guid>> laterAnswers = [];
        ChatMessage? newestReply = null;

        for (var index = messages.Count - 1; index >= 0; index--)
        {
            var message = messages[index];
            var original = source.GetValueOrDefault(message.Key);
            if (message.FromPerson)
            {
                var given = (original?.Parts.Select(part => part.Answer).OfType<CardAnswer>() ?? []).ToArray();
                foreach (var answer in given)
                {
                    answers.TryAdd(answer.ToolCallId, answer);
                }

                laterAnswers.Add(RunsOf(given, cardRuns));
                continue;
            }

            newestReply ??= message;
            if (!message.Tools.Any(tool => tool.Card is not null))
            {
                continue;
            }

            var newest = newestReply.Key == message.Key || (message.RunId is not null && newestReply.RunId == message.RunId);
            var principal = original?.RunPrincipalUserId;
            var movedOn = HasMovedOn(laterAnswers, message.RunId);
            var cards = message.Tools.Select(tool => Status(tool, reader, principal, newest, movedOn, answers))
                .OfType<ToolCard>().ToArray();
            messages[index] = message with { Tools = cards };
        }
    }

    public static string ChosenWords(CardSpec card, CardAnswer answer, string actor = "You")
    {
        if (card is FormSpec)
        {
            return $"{actor} sent this form.";
        }

        var options = card switch
        {
            ChoicesSpec choices => choices.Choices,
            RepliesSpec replies => replies.Replies,
            _ => [],
        };
        var labels = string.Join(", ", (answer.Choices ?? []).Where(index => index >= 0 && index < options.Count)
            .Select(index => options[index]));
        return (labels.Length > 0, answer.Text) switch
        {
            (true, { Length: > 0 } text) => $"{actor} chose {labels} and answered: {text}",
            (true, _) => $"{actor} chose {labels}.",
            (_, { } text) => $"{actor} answered: {text}",
            _ => string.Empty,
        };
    }

    #endregion

    #region Private Methods

    private static Dictionary<Guid, Guid> CardRuns(IReadOnlyList<ChatMessage> messages)
    {
        Dictionary<Guid, Guid> runs = [];
        foreach (var message in messages)
        {
            if (message.RunId is not { } runId)
            {
                continue;
            }

            foreach (var tool in message.Tools)
            {
                runs[tool.Id] = runId;
            }
        }

        return runs;
    }

    private static IReadOnlyList<Guid> RunsOf(IReadOnlyList<CardAnswer> answers, IReadOnlyDictionary<Guid, Guid> cardRuns) =>
        [.. answers.Select(answer => cardRuns.GetValueOrDefault(answer.ToolCallId, Guid.Empty)).Distinct()];

    private static bool HasMovedOn(IReadOnlyList<IReadOnlyList<Guid>> laterAnswers, Guid? runId) =>
        laterAnswers.Any(runs => runs.Count == 0 || runId is not { } cardRun || runs.Any(other => other != cardRun));

    private static ToolCard? Status(
        ToolCard tool, CardReader? reader, Guid? principal, bool newest, bool movedOn,
        IReadOnlyDictionary<Guid, CardAnswer> answers)
    {
        if (tool.Card is not { } card)
        {
            return tool;
        }

        if (card is not (RepliesSpec or ChoicesSpec or FormSpec or ChecklistSpec or TableSpec or BoardSpec))
        {
            return tool with { CardStatus = new(CardState.NotShown, NotShown) };
        }

        if (card is ChecklistSpec or TableSpec or BoardSpec)
        {
            return tool with { CardStatus = new(CardState.Waiting) };
        }

        var canAnswer = reader is { ReadOnly: false } && (principal == reader.UserId || (principal is null && !reader.IsShared));
        var answer = answers.GetValueOrDefault(tool.Id);
        if (card is RepliesSpec && (!newest || movedOn || answer is not null || !canAnswer))
        {
            return null;
        }

        var name = principal is { } person ? reader?.NameOf?.Invoke(person) : null;
        if (answer is not null)
        {
            var mine = principal is null || principal == reader?.UserId;
            var words = ChosenWords(card, answer, mine ? "You" : name ?? "The person who received this card");
            return tool with { CardStatus = new(mine ? CardState.Answered : CardState.AnsweredBySomeoneElse, words, answer) };
        }

        if (movedOn)
        {
            return tool with { CardStatus = new(CardState.Closed, Closed) };
        }

        return canAnswer
            ? tool with { CardStatus = new(CardState.Waiting, Waiting) }
            : tool with
            {
                CardStatus = new(CardState.ReadOnly, reader is null or { ReadOnly: true } ? null : $"Only {name ?? "the person who received this card"} can answer this."),
            };
    }

    #endregion
}
