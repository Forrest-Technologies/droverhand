namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// Reactions in the conversation: the bar's six keys, the chips under a message, a change at once with a rollback on
/// failure, good replacing bad, a signal that reads one message's reactions again, and what they read back as.
/// </summary>
public sealed class ReactionTests : WorkspaceTest
{
    #region Private Fields

    private static readonly Guid connectionId = Guid.Parse("0196f1a0-0000-7000-8000-000000000003");

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-000000000004");

    private static readonly Guid threadId = Guid.Parse("0196f1a0-0000-7000-8000-000000000005");

    private static readonly Guid questionId = Guid.Parse("0196f1a0-0000-7000-8000-000000000006");

    private static readonly Guid replyId = Guid.Parse("0196f1a0-0000-7000-8000-000000000007");

    private static readonly string[] order = ["love", "good", "bad", "laugh", "emphasis", "question"];

    #endregion

    #region Constructors

    public ReactionTests()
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

    #region The Bar

    [Fact]
    public void The_bar_offers_six_keys_in_order_on_a_reply_and_on_the_persons_own_message()
    {
        ChatRows.ReactionKeys(new ChatMessage(Guid.NewGuid().ToString(), false, "A sample reply.")).Should().Equal(order);
        ChatRows.ReactionKeys(new ChatMessage(Guid.NewGuid().ToString(), true, "A sample message.")).Should().Equal(order);
        order.Should().Equal("love", "good", "bad", "laugh", "emphasis", "question");
    }

    [Fact]
    public void The_bar_is_left_out_on_a_streaming_pending_or_withheld_message()
    {
        var message = new ChatMessage(Guid.NewGuid().ToString(), false, "A sample reply.");

        ChatRows.ReactionKeys(message with { Streaming = true }).Should().BeEmpty();
        ChatRows.ReactionKeys(message with { Pending = true }).Should().BeEmpty();
        ChatRows.ReactionKeys(message with { Withheld = true }).Should().BeEmpty();
        ChatRows.ReactionKeys(message with { Key = "not stored yet" }).Should().BeEmpty("the server takes a reaction by the message's id");
        ChatRows.ReactionKeys(message).Should().HaveCount(6);
    }

    [Fact]
    public void The_bar_is_in_the_menu_opened_by_the_more_button_as_well_as_by_long_press()
    {
        var reply = new ChatMessage(Guid.NewGuid().ToString(), false, string.Empty);

        ChatRows.MessageActions(reply, canResend: false, canAnother: false, canDelete: false, canChange: false).Should().BeEmpty();
        ChatRows.OpensMenu(reply, []).Should().BeTrue("the reaction bar is something the menu holds");
        ChatRows.ShowsMoreButton(reply, []).Should().BeTrue("the button is a way to the bar, beside the long press");
        ChatRows.ShowsMoreButton(reply with { Streaming = true }, []).Should().BeFalse("a reply still arriving offers no bar");
    }

    #endregion

    #region Changing A Reaction

    [Fact]
    public async Task A_reaction_changes_at_once_and_rolls_back_with_a_toast_on_failure()
    {
        Server.Answer("GET", $"{Space}/threads/{threadId}/messages", Messages());
        var love = $"{Space}/threads/{threadId}/messages/{replyId}/reactions/love";
        var good = $"{Space}/threads/{threadId}/messages/{replyId}/reactions/good";
        Server.Answer("PUT", love, new[] { new ReactionSummary("love", 1, true) });
        var held = Server.Hold("PUT", love);
        await Go($"/talk/{botId}");
        await Until(() => MainPane.Messages.Should().HaveCount(2));

        var saving = Do(() => MainPane.React(replyId, "love"));

        await Until(() => Chat(MainPane, replyId).Reactions.Should().ContainSingle(reaction => reaction.Key == "love" && reaction.Mine));
        held.SetResult();
        await saving;
        Chat(MainPane, replyId).Reactions.Should().Equal(new ReactionSummary("love", 1, true));
        Server.Sent("PUT", love).Should().ContainSingle();

        Server.Answer("PUT", good, HttpStatusCode.InternalServerError);
        await Do(() => MainPane.React(replyId, "good"));

        Chat(MainPane, replyId).Reactions.Should().Equal(new ReactionSummary("love", 1, true));
        var toast = Toasts.Toasts.Should().ContainSingle().Subject;
        toast.Kind.Should().Be(ToastKind.Error);
        toast.Message.Should().StartWith("DroverHand could not save that reaction. ");
    }

    [Fact]
    public async Task Choosing_good_removes_bad()
    {
        Server.Answer("GET", $"{Space}/threads/{threadId}/messages", Messages(new ReactionSummary("bad", 1, true)));
        var good = $"{Space}/threads/{threadId}/messages/{replyId}/reactions/good";
        Server.Answer("PUT", good, new[] { new ReactionSummary("good", 1, true) });
        var held = Server.Hold("PUT", good);
        await Go($"/talk/{botId}");
        await Until(() => MainPane.Messages.Should().HaveCount(2));

        var saving = Do(() => MainPane.React(replyId, "good"));

        await Until(() =>
        {
            var message = Chat(MainPane, replyId);
            message.Reactions.Should().ContainSingle(reaction => reaction.Key == "good" && reaction.Mine);
            message.Reactions.Should().NotContain(reaction => reaction.Key == "bad");
        });
        held.SetResult();
        await saving;
        Chat(MainPane, replyId).Reactions.Should().Equal(new ReactionSummary("good", 1, true));
    }

    #endregion

    #region Reading Reactions

    [Fact]
    public async Task Message_changed_for_the_open_thread_reads_that_messages_reactions_again()
    {
        var signals = Server.Stream($"{Space}/stream");
        await Go($"/talk/{botId}");
        await Until(() => MainPane.Messages.Should().HaveCount(2));
        var reactions = $"{Space}/threads/{threadId}/messages/{replyId}/reactions";
        Server.Answer("GET", reactions, new[] { new ReactionSummary("laugh", 2, false) });

        await signals.Send(new UserSignal(UserSignalKinds.MessageChanged, threadId, null, replyId));

        await Until(() => Chat(MainPane, replyId).Reactions.Should().Equal(new ReactionSummary("laugh", 2, false)));
        Server.Sent("GET", reactions).Should().ContainSingle("only that message's reactions are read");
        Server.Sent("GET", $"{Space}/threads/{threadId}/messages/page").Should().ContainSingle("the conversation is not read again");
    }

    [Fact]
    public async Task Reactions_come_back_after_a_reload()
    {
        Server.Answer("GET", $"{Space}/threads/{threadId}/messages", HttpStatusCode.InternalServerError);
        await Go($"/talk/{botId}");
        await Until(() => MainPane.LoadFailed.Should().BeTrue());
        Server.Answer("GET", $"{Space}/threads/{threadId}/messages", Messages(new ReactionSummary("emphasis", 3, true)));

        await Do(MainPane.Reload);

        await Until(() => MainPane.LoadFailed.Should().BeFalse());
        await Until(() => Chat(MainPane, replyId).Reactions.Should().Equal(new ReactionSummary("emphasis", 3, true)));
    }

    [Fact]
    public void Chip_names_say_the_count_and_whether_it_includes_you()
    {
        ChatRows.ChipName(new ReactionSummary("love", 1, true)).Should().Be("Love, you");
        ChatRows.ChipName(new ReactionSummary("love", 1, false)).Should().Be("Love, 1 person");
        ChatRows.ChipName(new ReactionSummary("good", 3, true)).Should().Be("Good, 3 people including you");
        ChatRows.ChipName(new ReactionSummary("bad", 2, false)).Should().Be("Bad, 2 people");
        ChatRows.ChipName(new ReactionSummary("emphasis", 4, true)).Should().Be("Emphasize, 4 people including you");
    }

    #endregion

    #region Private Methods

    private static MessageResponse[] Messages(params ReactionSummary[] reactions) =>
    [
        new(questionId, threadId, 1, "user", null, [new("text") { Text = "Sample question" }], DateTimeOffset.UnixEpoch)
        {
            AuthorUserId = Person.UserId,
        },
        new(replyId, threadId, 2, "assistant", null, [new("text") { Text = "Sample answer" }], DateTimeOffset.UnixEpoch)
        {
            Reactions = reactions,
        },
    ];

    private static ChatMessage Chat(ConversationViewModel pane, Guid messageId) =>
        pane.Messages.Single(message => message.Key == messageId.ToString());

    #endregion
}
