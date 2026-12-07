namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// A message a bot wrote on its own, in the conversation: it carries its row of chips, nothing else does, and the same
/// row is kept when the conversation is read again.
/// </summary>
public sealed class OutreachConversationTests : WorkspaceTest
{
    #region Private Fields

    private static readonly Guid connectionId = Guid.Parse("0196f1a0-0000-7000-8000-000000000003");

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-000000000004");

    private static readonly Guid threadId = Guid.Parse("0196f1a0-0000-7000-8000-000000000005");

    private static readonly Guid questionId = Guid.Parse("0196f1a0-0000-7000-8000-000000000006");

    private static readonly Guid replyId = Guid.Parse("0196f1a0-0000-7000-8000-000000000007");

    private static readonly Guid reachedId = Guid.Parse("0196f1a0-0000-7000-8000-000000000008");

    #endregion

    #region Constructors

    public OutreachConversationTests()
    {
        Server.Answer("GET", $"{Space}/model-connections", new[] { Connection });
        Server.Answer("GET", $"{Space}/bots", new[] { Bot });
        Server.Answer("GET", $"{Space}/bots/{botId}/threads", new[] { Thread });
        Server.Answer("PUT", $"{Space}/bots/{botId}/main-thread", Thread);
        Server.Answer("GET", $"{Space}/threads/{threadId}", Thread);
        Server.Answer("GET", $"{Space}/threads/{threadId}/messages", Messages());
    }

    #endregion

    #region Properties

    private static ModelConnectionSummary Connection { get; } =
        new(connectionId, "Sample connection", "venice", null, true, "connected", null, [], null, null);

    private static BotSummary Bot { get; } = new(botId, "Marshal", "marshal", "Sample instructions", connectionId, "sample-default", "active");

    private static ThreadSummary Thread { get; } = new(threadId, botId, null, false, DateTimeOffset.UnixEpoch, null, IsMain: true);

    private ConversationViewModel MainPane => Talk.MainPane!;

    #endregion

    #region The Row

    [Fact]
    public async Task Only_a_message_the_bot_wrote_on_its_own_carries_the_row()
    {
        await Go($"/talk/{botId}");
        await Until(() => MainPane.Messages.Should().HaveCount(3));

        var reached = Chat(reachedId);
        reached.Outreach.Should().NotBeNull();
        reached.Outreach!.Kind.Should().Be("heads_up");
        reached.Outreach.Label.Should().Be("On its own");
        Chat(replyId).Outreach.Should().BeNull();
        Chat(questionId).Outreach.Should().BeNull();
    }

    [Fact]
    public async Task The_same_row_is_kept_when_the_conversation_is_read_again_and_follows_what_the_server_stored()
    {
        var signals = Server.Stream($"{Space}/stream");
        await Go($"/talk/{botId}");
        await Until(() => MainPane.Messages.Should().HaveCount(3));
        var before = Chat(reachedId).Outreach;
        Server.Answer("GET", $"{Space}/threads/{threadId}/messages", Messages(new OutreachResponse("heads_up", "sent", "useful", null)));

        await signals.Send(new UserSignal(UserSignalKinds.ThreadChanged, threadId, null));

        await Until(() => Chat(reachedId).Outreach!.IsUseful.Should().BeTrue());
        Chat(reachedId).Outreach.Should().BeSameAs(before, "a redraw keeps the card a person may be pressing");
    }

    #endregion

    #region Test Data And Calls

    private static MessageResponse[] Messages(OutreachResponse? outreach = null) =>
    [
        new(questionId, threadId, 1, "user", null, [new("text") { Text = "Sample question" }], DateTimeOffset.UnixEpoch)
        {
            AuthorUserId = Person.UserId,
        },
        new(replyId, threadId, 2, "assistant", null, [new("text") { Text = "Sample answer" }], DateTimeOffset.UnixEpoch),
        new(reachedId, threadId, 3, "assistant", null, [new("text") { Text = "A sample heads up." }], DateTimeOffset.UnixEpoch)
        {
            Outreach = outreach ?? new OutreachResponse("heads_up", "sent", null, null),
        },
    ];

    private ChatMessage Chat(Guid messageId) => MainPane.Messages.Single(message => message.Key == messageId.ToString());

    #endregion
}
