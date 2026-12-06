namespace Drover.Data.Tests;

/// <summary>
/// Rules for every bot in a space are rows of <c>bot_rules</c> with no bot. The generated isolation suite covers the
/// table; these tests read it the way the engine does: a bot follows its space's rules first, never another space's,
/// and the database refuses a bot's own rule that claims to be locked or switched off for some bots.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class SpaceRuleTests(PostgresFixture postgres)
{
    #region Tests

    [Fact]
    public async Task A_bot_follows_its_space_rules_first_and_never_another_spaces()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var top = await SaveBot(provider, world.SpaceA, world.UserA1, null);
        var child = await SaveBot(provider, world.SpaceA, world.UserA1, top);
        var elsewhere = await SaveBot(provider, world.SpaceB, world.UserB1, null);
        var forAll = await SaveRule(provider, world.SpaceA, world.UserA1, null, "Ask before writes");
        var onTop = await SaveRule(provider, world.SpaceA, world.UserA1, top.Id, "Quiet hours");
        var own = await SaveRule(provider, world.SpaceA, world.UserA1, child.Id, "No keys");
        await SaveRule(provider, world.SpaceB, world.UserB1, null, "Another space's rule");

        var followed = await ListAlongPath(provider, world.SpaceA, world.UserA1, child.Id);
        var other = await ListAlongPath(provider, world.SpaceB, world.UserB1, elsewhere.Id);

        followed.Select(found => found.Rule.Id).Should().Equal([forAll.Id, onTop.Id, own.Id], "the space's rules come first, then those above, then the bot's own");
        followed[0].Distance.Should().Be(InheritedRule.SpaceDistance);
        followed[0].BotName.Should().BeEmpty();
        other.Select(found => found.Rule.Name).Should().Equal(["Another space's rule"], "a space's rules never reach a bot in another space");
    }

    [Fact]
    public async Task A_space_rule_switched_off_for_one_bot_is_listed_as_off_there_only()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var first = await SaveBot(provider, world.SpaceA, world.UserA1, null);
        var second = await SaveBot(provider, world.SpaceA, world.UserA1, null);
        var rule = await SaveRule(provider, world.SpaceA, world.UserA1, null, "Quiet hours", offFor: [first.Id]);

        (await ListAlongPath(provider, world.SpaceA, world.UserA1, first.Id)).Should().ContainSingle()
            .Which.Should().Match<InheritedRule>(found => found.Rule.Id == rule.Id && found.OffHere);
        (await ListAlongPath(provider, world.SpaceA, world.UserA1, second.Id)).Should().ContainSingle()
            .Which.OffHere.Should().BeFalse();
    }

    [Fact]
    public async Task A_bots_own_rule_cannot_be_locked_or_switched_off_for_some_bots()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bot = await SaveBot(provider, world.SpaceA, world.UserA1, null);

        var locked = () => SaveRule(provider, world.SpaceA, world.UserA1, bot.Id, "Locked on a bot", locked: true);
        var offSomewhere = () => SaveRule(provider, world.SpaceA, world.UserA1, bot.Id, "Off on a bot", offFor: [bot.Id]);
        var lockedAndOff = () => SaveRule(provider, world.SpaceA, world.UserA1, null, "Locked and off", locked: true, offFor: [bot.Id]);

        (await locked.Should().ThrowAsync<DbUpdateException>()).WithInnerException<PostgresException>()
            .Which.ConstraintName.Should().Be("ck_bot_rules_space_only");
        (await offSomewhere.Should().ThrowAsync<DbUpdateException>()).WithInnerException<PostgresException>()
            .Which.ConstraintName.Should().Be("ck_bot_rules_space_only");
        (await lockedAndOff.Should().ThrowAsync<DbUpdateException>()).WithInnerException<PostgresException>()
            .Which.ConstraintName.Should().Be("ck_bot_rules_locked_for_all");
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private static async Task<Bot> SaveBot(IServiceProvider provider, Guid spaceId, Guid userId, Bot? parent)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection, parent);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, parent is null ? [] : [parent]);
        await session.Commit();
        return bot;
    }

    private static async Task<BotRule> SaveRule(
        IServiceProvider provider,
        Guid spaceId,
        Guid userId,
        Guid? botId,
        string name,
        bool locked = false,
        List<Guid>? offFor = null)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var rule = new BotRule
        {
            BotId = botId,
            Name = name,
            Checkpoint = RuleCheckpoint.BeforeTool,
            Effect = RuleEffect.Ask,
            Locked = locked,
            OffForBotIds = offFor ?? [],
            CreatedByUserId = userId,
        };
        session.Db.BotRules.Add(rule);
        await session.Commit();
        return rule;
    }

    private static async Task<List<InheritedRule>> ListAlongPath(IServiceProvider provider, Guid spaceId, Guid userId, Guid botId)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        return await new BotRuleRepository(session.Db).ListRulesAlongPath(botId, Token);
    }

    #endregion
}
