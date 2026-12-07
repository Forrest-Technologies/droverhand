namespace Drover.Ui.Chat;

/// <summary>Keeps card text before card states remove anything, then adds each person's answer quote.</summary>
internal static class CardQuotes
{
    #region Public Methods

    public static Action Apply(List<ChatMessage> messages, IReadOnlyList<MessageView> stored)
    {
        var source = stored.ToDictionary(message => message.Id.ToString());
        var cards = messages.SelectMany(message => message.Tools)
            .Where(tool => tool.Card is not null)
            .GroupBy(tool => tool.Id)
            .ToDictionary(group => group.Key, group => group.Last().Card!);
        return () =>
        {
            var reachable = messages.SelectMany(message => message.Tools)
                .Where(tool => tool.Card is not null)
                .Select(tool => tool.Id)
                .ToHashSet();

            for (var index = 0; index < messages.Count; index++)
            {
                var message = messages[index];
                if (!message.FromPerson
                    || source.GetValueOrDefault(message.Key)?.Parts
                        .Select(part => part.Answer)
                        .OfType<CardAnswer>()
                        .FirstOrDefault() is not { } answer)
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
}
