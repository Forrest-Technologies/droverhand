namespace Drover.Data.Tests;

/// <summary>
/// Deleting messages takes rows out of the conversation shown without erasing them. The positions of the messages
/// shown keep running from one without a gap, the shelved versions beyond the deleted message move with them, and
/// putting the rows back restores every position.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class MessageSpliceTests(PostgresFixture postgres)
{
    #region Splice

    [Fact]
    public async Task Splicing_closes_the_gap_in_every_version_and_putting_the_rows_back_opens_it_again()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var thread = await NewThread(provider, world.SpaceA, world.UserA1);
        var (a, b, c, d) = (Said(thread, "a"), Said(thread, "b"), Said(thread, "c"), Said(thread, "d"));
        await Append(provider, world, thread, a, b, c, d);
        var edited = Said(thread, "c2");

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var messages = new MessageRepository(session.Db);
            await messages.Shelve(thread.Id, 3, DateTimeOffset.UtcNow, Token);
            messages.AddVersion(thread, c, edited);
            await session.Commit();
        }

        var deletedAt = new DateTimeOffset(DateTimeOffset.UtcNow.Ticks - (DateTimeOffset.UtcNow.Ticks % 10), TimeSpan.Zero);

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            await new MessageRepository(session.Db).Splice(thread.Id, [b.Id], deletedAt, Token);
            await session.Commit();
        }

        var spliced = await Positions(provider, world, thread);

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            await new MessageRepository(session.Db).Unsplice(thread.Id, deletedAt, Token);
            await session.Commit();
        }

        var back = await Positions(provider, world, thread);

        spliced["a"].Should().Be(1);
        spliced["b"].Should().Be(2, "the deleted row keeps its place");
        spliced["c2"].Should().Be(2, "what followed it moved up");
        spliced["c"].Should().Be(2, "the shelved version moved with it");
        spliced["d"].Should().Be(3);
        back.Should().Equal(new Dictionary<string, int> { ["a"] = 1, ["b"] = 2, ["c"] = 3, ["c2"] = 3, ["d"] = 4 });
        (await ShownTexts(provider, world, thread)).Should().Equal("a", "b", "c2");
    }

    [Fact]
    public async Task A_spliced_message_is_in_no_list_and_never_comes_back_through_a_version_change()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var thread = await NewThread(provider, world.SpaceA, world.UserA1);
        var (a, b, c) = (Said(thread, "a"), Said(thread, "b"), Said(thread, "c"));
        await Append(provider, world, thread, a, b, c);
        var pending = Said(thread, "waiting");

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var messages = new MessageRepository(session.Db);
            messages.AddPending(thread, pending);
            await session.Commit();
        }

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var messages = new MessageRepository(session.Db);
            await messages.Splice(thread.Id, [b.Id], DateTimeOffset.UtcNow, Token);
            (await messages.DeletePending(pending.Id, DateTimeOffset.UtcNow, Token)).Should().BeTrue();
            (await messages.DeletePending(pending.Id, DateTimeOffset.UtcNow, Token)).Should().BeFalse("it is gone already");
            await session.Commit();
        }

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var messages = new MessageRepository(session.Db);
            await messages.Shelve(thread.Id, 1, DateTimeOffset.UtcNow, Token);
            await messages.Restore(thread.Id, a.Id, Token);
            await session.Commit();
        }

        (await ShownTexts(provider, world, thread)).Should().Equal("a", "c");

        await using var check = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var repository = new MessageRepository(check.Db);
        (await repository.ListPendingMessages(thread.Id, Token)).Should().BeEmpty();
        (await repository.ListVersions(thread.Id, Token)).Should().BeEmpty();
    }

    #endregion

    #region Isolation

    [Fact]
    public async Task Another_space_and_another_members_private_thread_cannot_delete_or_move_a_message()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var thread = await NewThread(provider, world.SpaceA, world.UserA1);
        var (a, b, c) = (Said(thread, "a"), Said(thread, "b"), Said(thread, "c"));
        await Append(provider, world, thread, a, b, c);

        foreach (var (space, user) in new[] { (world.SpaceB, world.UserB1), (world.SpaceA, world.UserA2) })
        {
            await using var session = await TenantSession.Open(provider, space, user);
            var messages = new MessageRepository(session.Db);
            await messages.Splice(thread.Id, [b.Id], DateTimeOffset.UtcNow, Token);
            (await messages.DeletePending(b.Id, DateTimeOffset.UtcNow, Token)).Should().BeFalse();
            await session.Commit();
        }

        (await Positions(provider, world, thread)).Should().Equal(new Dictionary<string, int> { ["a"] = 1, ["b"] = 2, ["c"] = 3 });
        (await ShownTexts(provider, world, thread)).Should().Equal("a", "b", "c");
    }

    #endregion

    #region Test Operations

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private static Message Said(ChatThread thread, string text) => new()
    {
        ThreadId = thread.Id,
        AudienceUserId = thread.AudienceUserId,
        Role = MessageRole.User,
        AuthorUserId = thread.OwnerUserId,
        Parts = [new TextPart(text)],
    };

    private static async Task<ChatThread> NewThread(IServiceProvider provider, Guid spaceId, Guid owner)
    {
        await using var session = await TenantSession.Open(provider, spaceId, owner);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        var thread = CoreRows.NewThread(bot, owner, owner);
        thread.LastActivityAt = DateTimeOffset.UtcNow;
        session.Db.Threads.Add(thread);
        await session.Commit();
        return thread;
    }

    private static async Task Append(IServiceProvider provider, TenantWorld world, ChatThread thread, params Message[] messages)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        await new MessageRepository(session.Db).AppendMessages(thread, messages, Token);
        await session.Commit();
    }

    private static async Task<List<string>> ShownTexts(IServiceProvider provider, TenantWorld world, ChatThread thread)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var shown = await new MessageRepository(session.Db).ListMessages(thread.Id, Token);
        return [.. shown.Select(message => message.Parts.OfType<TextPart>().Single().Text)];
    }

    /// <summary>The position of every message of the thread, shown or not, by its text.</summary>
    private static async Task<Dictionary<string, int>> Positions(IServiceProvider provider, TenantWorld world, ChatThread thread)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var all = await session.Db.Messages.AsNoTracking().Where(message => message.ThreadId == thread.Id && message.Position != null).ToListAsync(Token);
        return all.ToDictionary(message => message.Parts.OfType<TextPart>().Single().Text, message => message.Position!.Value);
    }

    #endregion
}
