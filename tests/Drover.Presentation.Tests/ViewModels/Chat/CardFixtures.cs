namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>The recorded card conversation and the small builders the card tests share.</summary>
internal static class CardFixtures
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    private static readonly Guid thread = Guid.Parse("0196f1a0-0000-7000-8000-000000000132");

    private static readonly Guid run = Guid.Parse("0196f1a0-0000-7000-8000-000000000131");

    #endregion

    #region Properties

    public static Guid Person { get; } = Guid.Parse("0196f1a0-0000-7000-8000-000000000133");

    public static CardReader Reader { get; } = new(Person, ReadOnly: false, IsShared: false);

    #endregion

    #region Public Methods

    public static T Read<T>(string fixture) =>
        JsonSerializer.Deserialize<T>(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Fixtures", fixture)), json)!;

    public static MessageResponse[] Stored() => Read<MessageResponse[]>("agent-cards.messages.json");

    /// <summary>The cards of the recorded conversation up to the bot's reply, with nothing after it.</summary>
    public static IReadOnlyList<ToolCard> Waiting(CardReader? reader = null) =>
        [.. Stored().Take(2).Select(MessageView.From).ToChatMessages(cardReader: reader ?? Reader).AllTools().Where(tool => tool.Card is not null)];

    public static ToolCard Waiting<T>() where T : CardSpec => Waiting().Single(tool => tool.Card is T);

    public static CardViewModel Picker(Func<CardAnswer, Task<string?>> send) => new(Waiting<ChoicesSpec>(), send);

    public static CardViewModel Form(IReadOnlyList<CardField> fields, Func<CardAnswer, Task<string?>> send)
    {
        var original = Waiting<FormSpec>();
        return new CardViewModel(original with { Card = (FormSpec)original.Card! with { Fields = fields } }, send);
    }

    public static MessageResponse PersonSays(string text, CardAnswer? answer = null) =>
        new(Guid.NewGuid(), thread, null, "user", null, answer is null
            ? [new MessagePartResponse("text") { Text = text }]
            : [new MessagePartResponse("text") { Text = text }, new MessagePartResponse("answer") { Answer = answer }],
            DateTimeOffset.Parse("2026-11-28T12:05:00Z", CultureInfo.InvariantCulture));

    public static MessageResponse BotSays(string text, Guid runId) =>
        new(Guid.NewGuid(), thread, null, "assistant", runId, [new MessagePartResponse("text") { Text = text }],
            DateTimeOffset.Parse("2026-11-28T12:06:00Z", CultureInfo.InvariantCulture), RunPrincipalUserId: Person);

    public static Guid CardId(int index) => Guid.Parse($"0196f1a0-0000-7000-8000-{150 + index:D12}");

    /// <summary>A bot reply holding these cards, as the server stores it: a call and a result for each, in order.</summary>
    public static IReadOnlyList<MessageResponse> Sent(params CardSpec[] cards)
    {
        var at = DateTimeOffset.Parse("2026-11-28T12:00:00Z", CultureInfo.InvariantCulture);
        var calls = cards.Select((_, index) => new MessagePartResponse("tool_call")
        {
            ToolCallId = CardId(index),
            ToolName = "conversation_show",
            Arguments = "{}",
        });
        var results = cards.Select((card, index) => new MessagePartResponse("tool_result")
        {
            ToolCallId = CardId(index),
            Result = JsonSerializer.Serialize(card, json),
        });
        return
        [
            new(Guid.NewGuid(), thread, null, "assistant", run, [.. calls], at, RunPrincipalUserId: Person),
            new(Guid.NewGuid(), thread, null, "tool", run, [.. results], at, RunPrincipalUserId: Person),
        ];
    }

    public static IReadOnlyList<ChatMessage> Draw(IEnumerable<MessageResponse> messages, CardReader? reader = null) =>
        messages.Select(MessageView.From).ToChatMessages(cardReader: reader ?? Reader);

    #endregion
}
