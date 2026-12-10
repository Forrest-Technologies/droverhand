namespace Drover.Ui.Chat;

/// <summary>Keeps card text before card states remove anything, then adds each person's answer quote.</summary>
internal static class CardQuotes
{
    #region Public Methods

    public static Action Apply(List<ChatMessage> messages, IReadOnlyDictionary<string, MessageView> source)
    {
        var hasAnswers = false;
        foreach (var message in messages)
        {
            if (message.FromPerson && source.TryGetValue(message.Key, out var original) && FirstAnswer(original) is not null)
            {
                hasAnswers = true;
                break;
            }
        }

        if (!hasAnswers)
        {
            return static () => { };
        }

        Dictionary<Guid, CardSpec> cards = [];
        foreach (var message in messages)
        {
            foreach (var tool in message.Tools)
            {
                if (tool.Card is { } card)
                {
                    cards[tool.Id] = card;
                }
            }
        }

        return () =>
        {
            HashSet<Guid> reachable = [];
            foreach (var message in messages)
            {
                foreach (var tool in message.Tools)
                {
                    if (tool.Card is not null)
                    {
                        reachable.Add(tool.Id);
                    }
                }
            }

            for (var index = 0; index < messages.Count; index++)
            {
                var message = messages[index];
                if (!message.FromPerson
                    || !source.TryGetValue(message.Key, out var original)
                    || FirstAnswer(original) is not { } answer)
                {
                    continue;
                }

                var text = cards.GetValueOrDefault(answer.ToolCallId) is { } card
                    ? !string.IsNullOrEmpty(card.Title) ? card.Title : card.Text
                    : null;
                messages[index] = message with
                {
                    Quote = new(
                        null,
                        text,
                        answer.ToolCallId,
                        null,
                        reachable.Contains(answer.ToolCallId)),
                };
            }
        };
    }

    #endregion

    #region Private Methods

    private static CardAnswer? FirstAnswer(MessageView message)
    {
        foreach (var part in message.Parts)
        {
            if (part.Answer is { } answer)
            {
                return answer;
            }
        }

        return null;
    }

    #endregion
}
