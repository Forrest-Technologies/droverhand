namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class InitiativeRailViewModelTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions web = new(JsonSerializerDefaults.Web);

    #endregion

    #region Plan Scrolling

    [Fact]
    public async Task Game_plan_view_scrolls_without_paging_buttons()
    {
        using var bench = new ChatBench();
        var bot = new BotSummary(
            Guid.Parse("0196f1a0-0000-7000-8000-000000000004"),
            "Marshal",
            "marshal",
            "Sample instructions",
            Guid.Empty,
            "sample-model",
            "active");
        List<PlanEntryBody> entries =
        [
            .. Enumerable.Range(1, 45).Select(index =>
                new PlanEntryBody(
                    Guid.CreateVersion7(),
                    "goals",
                    $"Sample goal {index}",
                    null,
                    "person",
                    null,
                    DateTimeOffset.UnixEpoch.AddMinutes(index))),
        ];
        bench.Server.Answer(
            "GET",
            $"{ChatBench.Space}/bots/{bot.Id}/initiative",
            new BotInitiativeResponse(
                true,
                true,
                "draft",
                ["conversations", "notes", "tool_reads"],
                new("21:00", "07:00", "UTC"),
                "08:00",
                new(),
                false,
                new(null, "USD", 0, 0, false),
                "ask",
                [],
                new(),
                "review",
                entries));
        var view = bench.Make<InitiativeRailViewModel>();
        view.Bot = bot;

        await view.ParametersSet();

        view.ShownPlan.Should().HaveCount(30, "only a scroll-sized window is drawn");
        view.HasEarlierPlanEntries.Should().BeTrue();
        view.RevealEarlierPlanEntries().Should().BeTrue();
        view.ShownPlan.Should().HaveCount(40);
        view.HasLaterPlanEntries.Should().BeFalse("the first window already reaches the newest entry");
    }

    #endregion

    #region The Morning Brief

    [Fact]
    public async Task A_brief_that_found_nothing_today_says_nothing_needed_the_person()
    {
        using var bench = new ChatBench();
        var bot = Marshal();
        bench.Server.Answer(
            "GET",
            $"{ChatBench.Space}/bots/{bot.Id}/initiative",
            Response() with { LastBriefAt = DateTimeOffset.Now, LastBriefSent = false });
        var view = bench.Make<InitiativeRailViewModel>();
        view.Bot = bot;

        await view.ParametersSet();

        view.BriefWords.Should().Be("Nothing needed you today");
    }

    [Fact]
    public async Task A_brief_that_was_sent_today_says_when()
    {
        using var bench = new ChatBench();
        var bot = Marshal();
        bench.Server.Answer(
            "GET",
            $"{ChatBench.Space}/bots/{bot.Id}/initiative",
            Response() with { LastBriefAt = DateTimeOffset.Now, LastBriefSent = true });
        var view = bench.Make<InitiativeRailViewModel>();
        view.Bot = bot;

        await view.ParametersSet();

        view.BriefWords.Should().StartWith("Marshal sent your morning brief at ");
    }

    [Fact]
    public async Task A_brief_from_an_earlier_day_and_no_brief_at_all_say_nothing()
    {
        using var bench = new ChatBench();
        var bot = Marshal();
        bench.Server.Answer(
            "GET",
            $"{ChatBench.Space}/bots/{bot.Id}/initiative",
            Response() with { LastBriefAt = DateTimeOffset.Now.AddDays(-2), LastBriefSent = false });
        var view = bench.Make<InitiativeRailViewModel>();
        view.Bot = bot;

        await view.ParametersSet();

        view.BriefWords.Should().BeEmpty("yesterday's brief is not today's");
        bench.Server.Answer("GET", $"{ChatBench.Space}/bots/{bot.Id}/initiative", Response());
        await view.ParametersSet();
        view.BriefWords.Should().BeEmpty("before the first brief there is nothing to say");
    }

    #endregion

    #region Pause And Feeds

    [Fact]
    public async Task Pause_for_today_shows_when_it_ends_and_going_on_again_clears_it()
    {
        using var bench = new ChatBench();
        var bot = Marshal();
        var until = DateTimeOffset.UtcNow.AddHours(5);
        bench.Server.Answer("GET", $"{ChatBench.Space}/bots/{bot.Id}/initiative", Response());
        bench.Server.Answer("PUT", $"{ChatBench.Space}/bots/{bot.Id}/initiative/pause", Response() with { PausedUntil = until });
        var view = bench.Make<InitiativeRailViewModel>();
        view.Bot = bot;
        await view.ParametersSet();

        view.Paused.Should().BeFalse();
        view.PausedWords.Should().BeEmpty();
        await view.Pause(true);

        view.Paused.Should().BeTrue();
        view.PausedWords.Should().Contain("Paused for today").And.Contain("Marshal").And.Contain("midnight");
        bench.Server.Sent("PUT", $"{ChatBench.Space}/bots/{bot.Id}/initiative/pause").Single()
            .Should().Contain("\"paused\":true").And.Contain("\"timeZone\"");

        bench.Server.Answer("PUT", $"{ChatBench.Space}/bots/{bot.Id}/initiative/pause", Response());
        await view.Pause(false);

        view.Paused.Should().BeFalse();
        view.PausedWords.Should().BeEmpty();
    }

    [Fact]
    public async Task A_pause_that_has_ended_is_not_shown_as_a_pause()
    {
        using var bench = new ChatBench();
        var bot = Marshal();
        bench.Server.Answer(
            "GET",
            $"{ChatBench.Space}/bots/{bot.Id}/initiative",
            Response() with { PausedUntil = DateTimeOffset.UtcNow.AddMinutes(-1) });
        var view = bench.Make<InitiativeRailViewModel>();
        view.Bot = bot;

        await view.ParametersSet();

        view.Paused.Should().BeFalse();
    }

    [Fact]
    public async Task Change_feeds_are_shown_only_while_tool_reads_are_on_and_the_choice_is_saved_with_the_settings()
    {
        using var bench = new ChatBench();
        var bot = Marshal();
        var calendar = Guid.CreateVersion7();
        var mail = Guid.CreateVersion7();
        var answer = Response() with
        {
            ChangeFeeds = [new(calendar, "list_events", "Calendar", true), new(mail, "unread_count", "Mail", false)],
        };
        bench.Server.Answer("GET", $"{ChatBench.Space}/bots/{bot.Id}/initiative", answer);
        bench.Server.Answer("PUT", $"{ChatBench.Space}/bots/{bot.Id}/initiative", answer);
        var view = bench.Make<InitiativeRailViewModel>();
        view.Bot = bot;
        await view.ParametersSet();

        view.ShowsFeeds.Should().BeTrue();
        view.IsFeedChosen(calendar).Should().BeTrue();
        view.IsFeedChosen(mail).Should().BeFalse();
        view.ChooseFeed(mail, true);
        view.ChooseFeed(calendar, false);
        await view.Save();

        var sent = JsonSerializer.Deserialize<UpdateInitiativeRequest>(
            bench.Server.Sent("PUT", $"{ChatBench.Space}/bots/{bot.Id}/initiative").Single(),
            web);
        sent!.ChangeFeeds.Should().Equal(mail);
        view.ToolReads = false;
        view.ShowsFeeds.Should().BeFalse("a feed is a tool read");
    }

    [Theory]
    [InlineData("suggest", false)]
    [InlineData("draft", false)]
    [InlineData("act", true)]
    public async Task The_choice_after_reading_untrusted_text_matters_only_when_the_bot_may_act(string level, bool shown)
    {
        using var bench = new ChatBench();
        var bot = Marshal();
        bench.Server.Answer("GET", $"{ChatBench.Space}/bots/{bot.Id}/initiative", Response() with { Level = level });
        var view = bench.Make<InitiativeRailViewModel>();
        view.Bot = bot;

        await view.ParametersSet();

        view.ShowsAfterUntrusted.Should().Be(shown);
        view.ActAfterUntrusted.Should().Be("ask", "asking is the default");
        InitiativeRailViewModel.AfterUntrustedName("ask").Should().Be("Ask me first");
        InitiativeRailViewModel.AfterUntrustedName("allow").Should().Be("Go ahead anyway");
    }

    #endregion

    #region Test Data

    private static BotSummary Marshal() =>
        new(
            Guid.Parse("0196f1a0-0000-7000-8000-000000000004"),
            "Marshal",
            "marshal",
            "Sample instructions",
            Guid.Empty,
            "sample-model",
            "active");

    private static BotInitiativeResponse Response() =>
        new(
            true,
            true,
            "draft",
            ["conversations", "notes", "tool_reads"],
            new("21:00", "07:00", "UTC"),
            "08:00",
            new(),
            false,
            new(null, "USD", 0, 0, false),
            "ask",
            [],
            new(),
            "review",
            []);

    #endregion
}
