namespace Drover.Data.Tests;

/// <summary>
/// Reactions are rows of <c>message_reactions</c>: one per person, key and message; they carry the message's audience,
/// follow it when a thread is shared or narrowed, stay in their space, and go with the message.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class MessageReactionTests(PostgresFixture postgres)
{
    #region Storage

    [Fact]
    public async Task A_reaction_is_added_once_per_person_key_and_message()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var (thread, message) = await NewConversation(provider, world, shared: true);

        await Add(provider, world, thread, message, world.UserA1, "good");
        await Add(provider, world, thread, message, world.UserA1, "good");
        await Add(provider, world, thread, message, world.UserA1, "bad");
        await Add(provider, world, thread, message, world.UserA2, "good");

        (await Keys(provider, world, world.UserA1, message)).Should().BeEquivalentTo("good", "good", "bad");
        (await Count(provider, world, world.UserA1, message)).Should().Be(3, "the same person and key is one row, and another person or key is another");
    }

    [Fact]
    public async Task Reactions_follow_the_message_audience_when_a_thread_is_shared_or_narrowed()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var (thread, message) = await NewConversation(provider, world, shared: false);
        await Add(provider, world, thread, message, world.UserA1, "love");

        (await Count(provider, world, world.UserA2, message)).Should().Be(0, "the thread is private to its owner");

        await SetAudience(provider, world, world.UserA1, thread, world.SpaceA, Audience.Everyone);
        (await Count(provider, world, world.UserA2, message)).Should().Be(1, "sharing carries the new audience to the message and its reactions");

        await SetAudience(provider, world, world.UserA1, thread, world.SpaceA, world.UserA1);
        (await Count(provider, world, world.UserA2, message)).Should().Be(0, "narrowing takes them back");
        (await Count(provider, world, world.UserA1, message)).Should().Be(1);
    }

    [Fact]
    public async Task Cannot_react_to_a_message_in_another_space_or_another_persons_private_thread()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var (_, otherMessage) = await NewConversation(provider, world, shared: false, space: world.SpaceB, owner: world.UserB1);
        var (privateThread, privateMessage) = await NewConversation(provider, world, shared: false);

        var fromAnotherSpace = () => Add(provider, world, privateThread, otherMessage, world.UserA1, "good");
        var toAnotherPerson = () => Add(provider, world, privateThread, privateMessage, world.UserA2, "good");

        (await fromAnotherSpace.Should().ThrowAsync<PostgresException>())
            .Which.SqlState.Should().Be(PostgresErrorCodes.ForeignKeyViolation);
        (await toAnotherPerson.Should().ThrowAsync<PostgresException>())
            .Which.SqlState.Should().Be(PostgresErrorCodes.InsufficientPrivilege);
    }

    [Fact]
    public async Task Removing_a_message_for_good_removes_its_reactions()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var (thread, message) = await NewConversation(provider, world, shared: false);
        await Add(provider, world, thread, message, world.UserA1, "laugh");

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            await session.Execute("DELETE FROM messages WHERE id = @id", ("id", message.Id));
            await session.Commit();
        }

        (await Count(provider, world, world.UserA1, message)).Should().Be(0);
        (await Reactions(provider, world, world.UserA1, message)).Should().BeEmpty();
    }

    #endregion

    #region Test Setup

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private static async Task<(ChatThread Thread, Message Message)> NewConversation(
        IServiceProvider provider,
        TenantWorld world,
        bool shared,
        Guid? space = null,
        Guid? owner = null)
    {
        var spaceId = space ?? world.SpaceA;
        var person = owner ?? world.UserA1;
        await using var session = await TenantSession.Open(provider, spaceId, person);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        var thread = CoreRows.NewThread(bot, person, shared ? Audience.Everyone : person);
        session.Db.Threads.Add(thread);
        var message = CoreRows.NewMessage(thread, 1, "A message that takes reactions.");
        await new MessageRepository(session.Db).AppendMessages(thread, [message], Token);
        await session.Commit();
        return (thread, message);
    }

    private static async Task Add(
        IServiceProvider provider,
        TenantWorld world,
        ChatThread thread,
        Message message,
        Guid reactor,
        string key)
    {
        await using var session = await TenantSession.Open(provider, thread.SpaceId, reactor);
        await new MessageReactionRepository(session.Db).AddOnce(
            new MessageReaction
            {
                SpaceId = thread.SpaceId,
                AudienceUserId = thread.AudienceUserId,
                ThreadId = thread.Id,
                MessageId = message.Id,
                ReactorUserId = reactor,
                Key = key,
                CreatedAt = DateTimeOffset.UtcNow,
            },
            Token);
        await session.Commit();
    }

    private static async Task<IReadOnlyList<string>> Keys(IServiceProvider provider, TenantWorld world, Guid reader, Message message)
    {
        var found = await Reactions(provider, world, reader, message);
        return [.. found.Select(reaction => reaction.Key).Order()];
    }

    private static async Task<long> Count(IServiceProvider provider, TenantWorld world, Guid reader, Message message) =>
        (await Reactions(provider, world, reader, message)).Count;

    private static async Task<List<MessageReaction>> Reactions(IServiceProvider provider, TenantWorld world, Guid reader, Message message)
    {
        await using var session = await TenantSession.Open(provider, message.SpaceId, reader);
        return await new MessageReactionRepository(session.Db).ListForMessage(message.Id, Token);
    }

    private static async Task SetAudience(
        IServiceProvider provider,
        TenantWorld world,
        Guid actor,
        ChatThread thread,
        Guid spaceId,
        Guid audience)
    {
        await using var session = await TenantSession.Open(provider, spaceId, actor);
        await session.Execute(
            "UPDATE threads SET audience_user_id = @audience WHERE id = @thread",
            ("audience", audience),
            ("thread", thread.Id));
        await session.Commit();
    }

    #endregion
}
