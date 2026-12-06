namespace Drover.Server.Tests;

/// <summary>
/// The status page of a space, as its owner sees it on a self-hosted server: the server's own rows first, then one
/// row for each connection of the space, from what the connection last reported.
/// </summary>
public sealed class StatusApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task The_owner_sees_the_server_rows_and_each_is_green_on_a_fresh_server_but_the_public_address_and_sandboxes()
    {
        var (client, session, _) = await SetUpFirstAccount();
        await Services.GetRequiredService<ScheduleRunner>().SendDue(Token);

        var report = await Status(client, session.Spaces[0].Id);

        report.ServerRowsShown.Should().BeTrue();
        report.Rows.Where(row => row.Area == "server").Select(row => (row.Name, row.State)).Should().Equal(
            ("Database", "ok"),
            ("Migrations", "ok"),
            ("Key ring", "ok"),
            ("Public address", "warning"),
            ("Background work", "ok"),
            ("Scheduler", "ok"),
            ("Sandboxes", "off"),
            ("Notifications", "warning"));
        Row(report, "Database").Summary.Should().Contain("drover_app");
        Row(report, "Notifications").Summary.Should().Contain(PublicAddress.Variable, "notifications need the public https address");
        Row(report, "Public address").Summary.Should().Contain(PublicAddress.Variable);
    }

    [Fact]
    public async Task The_sandbox_row_names_the_setting_to_set_when_nothing_is_configured()
    {
        var (client, session, _) = await SetUpFirstAccount();

        var summary = Row(await Status(client, session.Spaces[0].Id), "Sandboxes").Summary;

        summary.Should().Contain("E2B_API_KEY")
            .And.Contain(SandboxServiceExtensions.KeySetting.Replace(":", "__", StringComparison.Ordinal))
            .And.Contain("docs/self-hosting.md");
    }

    [Fact]
    public async Task Each_model_connection_of_the_space_is_a_row_with_its_last_result_and_no_key()
    {
        var (client, session, _) = await SetUpFirstAccount();
        var checkedAt = DateTimeOffset.UtcNow.AddMinutes(-3);
        await SeedModelConnection(session.Spaces[0].Id, session.UserId, "Working", ConnectionStatus.Ready, checkedAt);
        await SeedModelConnection(session.Spaces[0].Id, session.UserId, "Broken", ConnectionStatus.Failed, checkedAt);

        var report = await Status(client, session.Spaces[0].Id);

        Row(report, "Working").Should().Match<StatusRow>(row => row.Area == "space" && row.State == "ok" && row.CheckedAt != null);
        Row(report, "Broken").State.Should().Be("problem");
    }

    [Fact]
    public async Task Another_space_s_connections_never_appear()
    {
        var (client, session, _) = await SetUpFirstAccount();
        var (_, _, otherUser, otherSpace) = await SeedPerson("neighbour");
        await SeedModelConnection(otherSpace, otherUser, "Neighbour's model", ConnectionStatus.Ready, DateTimeOffset.UtcNow);

        var report = await Status(client, session.Spaces[0].Id);

        report.Rows.Should().NotContain(row => row.Name == "Neighbour's model");
    }

    [Fact]
    public async Task A_member_who_is_not_an_admin_is_refused()
    {
        var (_, session, _) = await SetUpFirstAccount();
        var (email, password, _) = await SeedMember(session.Spaces[0].Id, "member", MembershipRole.Member);
        var member = NewClient();
        (await member.SignIn(email, password)).EnsureSuccessStatusCode();

        var response = await member.Get($"/api/spaces/{session.Spaces[0].Id}/status");

        response.StatusCode.Should().Be(HttpStatusCode.Forbidden);
    }

    [Fact]
    public async Task A_stranger_to_the_space_is_told_it_does_not_exist()
    {
        var (_, session, _) = await SetUpFirstAccount();
        var (email, password, _, _) = await SeedPerson("stranger");
        var stranger = NewClient();
        (await stranger.SignIn(email, password)).EnsureSuccessStatusCode();

        var response = await stranger.Get($"/api/spaces/{session.Spaces[0].Id}/status");

        response.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public void The_scheduler_row_is_working_while_it_has_looked_lately_and_says_when_it_last_looked_once_it_has_stopped()
    {
        var now = DateTimeOffset.UtcNow;

        var never = StatusEndpoints.Scheduler(null, null, now);
        var lately = StatusEndpoints.Scheduler(now.AddSeconds(-40), TimeSpan.Zero, now);
        var stopped = StatusEndpoints.Scheduler(now.AddMinutes(-12), TimeSpan.Zero, now);

        never.Should().Match<StatusRow>(row => row.Name == "Scheduler" && row.State == "warning" && row.CheckedAt == null);
        lately.Should().Match<StatusRow>(row => row.State == "ok" && row.CheckedAt == now.AddSeconds(-40));
        stopped.Should().Match<StatusRow>(row => row.State == "problem" && row.CheckedAt == now.AddMinutes(-12));
        stopped.Summary.Should().Be("Last looked for due schedules 12 minutes ago, so schedules are not being sent. Check the server log.");
    }

    [Fact]
    public async Task The_scheduler_row_says_when_the_clocks_differ()
    {
        const string Warning = "This server's clock is 5 minutes ahead of the database's, so due schedules are not claimed";
        Time.Advance(TimeSpan.FromMinutes(5));
        var (client, session, _) = await SetUpFirstAccount();
        var watch = Stopwatch.StartNew();

        while (!Logs.Entries.Any(entry => entry.Text.Contains(Warning, StringComparison.Ordinal)) && watch.Elapsed < TimeSpan.FromSeconds(20))
        {
            await Task.Delay(50, Token);
        }

        await Services.GetRequiredService<ScheduleRunner>().SendDue(Token);
        var row = Row(await Status(client, session.Spaces[0].Id), "Scheduler");

        Logs.Entries.Where(entry => entry.Text.Contains(Warning, StringComparison.Ordinal)).Should()
            .ContainSingle("the scheduler warns once, and not again for ten minutes")
            .Which.Level.Should().Be(LogLevel.Warning);
        row.Should().Match<StatusRow>(found => found.State == "problem" && found.Summary ==
            "This server's clock is 5 minutes ahead of the database's, so routines are not being sent. Set both clocks from the same time source.");
    }

    [Fact]
    public void The_scheduler_row_reads_as_working_while_the_clocks_are_close_and_says_which_way_they_differ_when_they_are_not()
    {
        var now = DateTimeOffset.UtcNow;

        var close = StatusEndpoints.Scheduler(now.AddSeconds(-20), TimeSpan.FromSeconds(40), now);
        var behind = StatusEndpoints.Scheduler(now.AddSeconds(-20), TimeSpan.FromMinutes(-90), now);
        var ahead = StatusEndpoints.Scheduler(now.AddSeconds(-20), TimeSpan.FromMinutes(2), now);

        close.Should().Match<StatusRow>(row => row.State == "ok" && row.Summary == "Working. Schedules that come due are sent within a minute.");
        behind.Should().Match<StatusRow>(row => row.State == "problem" && row.Summary ==
            "This server's clock is 90 minutes behind the database's, so routines are not being sent. Set both clocks from the same time source.");
        ahead.Summary.Should().StartWith("This server's clock is 2 minutes ahead of the database's");
    }

    [Fact]
    public async Task The_clock_warning_comes_again_only_after_ten_minutes()
    {
        const string Warning = "This server's clock is";
        var mine = new LogCapture();
        using var loggers = LoggerFactory.Create(builder => builder.AddProvider(mine));
        Time.Advance(TimeSpan.FromMinutes(5));
        var runner = Services.GetRequiredService<ScheduleRunner>();
        var loop = new ScheduleLoop(runner, Services.GetRequiredService<InitiativeRunner>(), Time, loggers.CreateLogger<ScheduleLoop>());
        await runner.SendDue(Token);
        int Warnings() => mine.Entries.Count(entry => entry.Level == LogLevel.Warning && entry.Text.StartsWith(Warning, StringComparison.Ordinal));

        loop.WarnWhenClocksDiffer();
        var afterTheFirstPass = Warnings();
        Time.Advance(ScheduleLoop.ClockWarningEvery - TimeSpan.FromSeconds(1));
        loop.WarnWhenClocksDiffer();
        var justBeforeTenMinutes = Warnings();
        Time.Advance(TimeSpan.FromSeconds(1));
        loop.WarnWhenClocksDiffer();
        var atTenMinutes = Warnings();

        afterTheFirstPass.Should().Be(1);
        justBeforeTenMinutes.Should().Be(1, "the warning is not repeated within ten minutes");
        atTenMinutes.Should().Be(2, "ten minutes after the last warning it comes again");
    }

    [Theory]
    [InlineData(60, "ok", null)]
    [InlineData(61, "problem", "This server's clock is 2 minutes ahead of the database's")]
    [InlineData(89, "problem", "This server's clock is 2 minutes ahead of the database's")]
    [InlineData(-3600, "ok", null)]
    [InlineData(-3601, "problem", "This server's clock is 61 minutes behind the database's")]
    public void The_scheduler_row_holds_both_ends_of_the_range_the_claim_accepts(int secondsAhead, string state, string? start)
    {
        var now = DateTimeOffset.UtcNow;

        var row = StatusEndpoints.Scheduler(now.AddSeconds(-20), TimeSpan.FromSeconds(secondsAhead), now);

        row.State.Should().Be(state);
        ScheduleRunner.ClaimsWith(TimeSpan.FromSeconds(secondsAhead)).Should().Be(state == "ok");

        if (start is not null)
        {
            row.Summary.Should().StartWith(start, "a difference past the range never reads as inside it");
        }
    }

    #endregion

    #region Private Methods

    private static StatusRow Row(StatusReport report, string name) => report.Rows.Single(row => row.Name == name);

    private static async Task<StatusReport> Status(ApiClient client, Guid spaceId)
    {
        var response = await client.Get($"/api/spaces/{spaceId}/status");
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        return (await response.Content.ReadFromJsonAsync<StatusReport>(Token))!;
    }

    private async Task SeedModelConnection(Guid spaceId, Guid userId, string name, ConnectionStatus status, DateTimeOffset checkedAt)
    {
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        provider.GetRequiredService<DroverDbContext>().ModelConnections.Add(new ModelConnection
        {
            SpaceId = spaceId,
            Name = name,
            Kind = "openai-compatible",
            BaseUrl = "https://models.example.test/v1",
            Status = status,
            LastCheckedAt = checkedAt,
        });
        await work.Commit(Token);
    }

    #endregion
}

/// <summary>The public address, from the variable a compose file passes through, and from the setting.</summary>
public sealed class PublicAddressTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        [PublicAddress.Variable] = "https://drover.example.test",
    };

    #endregion

    #region Public Methods

    [Fact]
    public async Task DROVER_PUBLIC_URL_sets_where_sign_ins_return_and_the_status_row_is_green()
    {
        var (client, session, _) = await SetUpFirstAccount();

        var report = (await (await client.Get($"/api/spaces/{session.Spaces[0].Id}/status")).Content.ReadFromJsonAsync<StatusReport>(Token))!;

        Services.GetRequiredService<IOptions<ToolSignInOptions>>().Value.RedirectUrl
            .Should().Be(new Uri("https://drover.example.test/oauth/mcp/callback"));
        report.Rows.Single(row => row.Name == "Public address").State.Should().Be("ok");
    }

    [Theory]
    [InlineData("", null, null)]
    [InlineData("not an address", null, null)]
    [InlineData("", "https://setting.example.test", "https://setting.example.test/")]
    [InlineData("https://variable.example.test", "https://setting.example.test", "https://variable.example.test/")]
    public void The_variable_wins_and_an_empty_or_unusable_value_counts_as_not_set(string variable, string? setting, string? expected)
    {
        var configuration = new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string, string?>
        {
            [PublicAddress.Variable] = variable,
            [PublicAddress.Setting] = setting,
        }).Build();

        var address = PublicAddress.Read(configuration);

        (address?.ToString()).Should().Be(expected);
    }

    [Fact]
    public void The_setup_address_is_the_public_one_or_each_listening_address_as_this_machine()
    {
        SetupCodeAnnouncer.SetupAddresses(new Uri("https://drover.example.test/any"), ["http://[::]:8080"])
            .Should().Equal("https://drover.example.test/setup");
        SetupCodeAnnouncer.SetupAddresses(null, ["http://[::]:8080", "http://+:8080", "http://127.0.0.1:5000/"])
            .Should().Equal("http://localhost:8080/setup", "http://127.0.0.1:5000/setup");
    }

    #endregion
}


/// <summary>A server with a sandbox key: the configured row stays quiet about the provider and the key.</summary>
public sealed class ConfiguredSandboxStatusApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly string key = SandboxKeySettingTests.NewKey();

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_sandbox_row_names_no_provider_when_one_is_configured()
    {
        var (client, session, _) = await SetUpFirstAccount();

        var response = await client.Get($"/api/spaces/{session.Spaces[0].Id}/status");
        var rows = (await response.Content.ReadFromJsonAsync<StatusReport>(Token))!.Rows;
        var row = rows.Single(found => found.Name == "Sandboxes");

        row.State.Should().Be("ok");
        row.Summary.Should().Contain("Configured").And.NotContain("E2B").And.NotContain("e2b").And.NotContain(key);
    }

    [Fact]
    public async Task The_sandbox_row_counts_sandboxes_left_at_a_previous_provider()
    {
        var (client, session, _) = await SetUpFirstAccount();
        await SeedSandboxOfAnotherProvider(session.Spaces[0].Id, session.UserId);

        await Services.GetRequiredService<SandboxSweep>().Sweep(Token);
        var response = await client.Get($"/api/spaces/{session.Spaces[0].Id}/status");
        var row = (await response.Content.ReadFromJsonAsync<StatusReport>(Token))!.Rows.Single(found => found.Name == "Sandboxes");

        row.State.Should().Be("warning");
        row.Summary.Should().Be(
            "Configured. 1 sandbox made by a provider this server no longer uses was taken out of use. It may still exist at that provider: remove it there.");
        row.Summary.Should().NotContain("previous").And.NotContain("e2b").And.NotContain(key);
    }

    #endregion

    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings =>
        new Dictionary<string, string?>(base.Settings) { [SandboxServiceExtensions.KeySetting] = key };

    #endregion

    #region Private Methods

    /// <summary>A removed bot's retired sandbox, made by a provider this server no longer uses.</summary>
    private async Task SeedSandboxOfAnotherProvider(Guid spaceId, Guid userId)
    {
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        var db = provider.GetRequiredService<DroverDbContext>();
        var connection = new ModelConnection { SpaceId = spaceId, Name = "Model", Kind = "openai-compatible", BaseUrl = "https://models.example.test/v1" };
        var bot = new Bot { SpaceId = spaceId, Name = "Left", Handle = "left", ModelConnectionId = connection.Id, Model = "sample", Status = BotStatus.Removed };
        db.ModelConnections.Add(connection);
        db.Bots.Add(bot);
        db.Sandboxes.Add(new Sandbox
        {
            SpaceId = spaceId,
            OwnerBotId = bot.Id,
            Provider = "previous",
            ProviderSandboxId = "previous-sandbox-1",
            State = SandboxState.Retiring,
            RetireAfter = Time.GetUtcNow().AddDays(7),
            ExpiresAt = Time.GetUtcNow().AddMinutes(10),
        });
        await work.Commit(Token);
    }

    #endregion
}
