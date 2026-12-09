namespace Drover.Engine.Tests.Sandboxes;

/// <summary>
/// The computer tools against a real Docker desktop sandbox: a scripted model takes a screenshot, clicks the terminal
/// in the panel, types <c>echo drover-$((6*7))</c>, presses Enter and takes another. Then the sandbox is paused
/// and resumed through the person's controls and a third screenshot is taken, which shows the display comes back after
/// the container's programs ended. The container has the same hardening as any other sandbox: read-only root, no
/// capabilities, no-new-privileges.
/// <para>
/// Explicit and marked Live, so the normal run and pull request CI never execute it. It needs DROVER_TEST_DOCKER=1, an
/// engine at DROVER_TEST_DOCKER_ENDPOINT (default <c>unix:///var/run/docker.sock</c>), and both images built:
/// <c>docker compose build sandbox-image sandbox-desktop-image</c> (names in DROVER_TEST_DOCKER_IMAGE and
/// DROVER_TEST_DOCKER_DESKTOP_IMAGE). The sandbox is destroyed at the end, pass or fail. Set DROVER_TEST_SCREENSHOT_DIR
/// to keep the three screenshots for a look. Run it with:
/// <c>DROVER_TEST_DOCKER=1 dotnet test --project tests/Drover.Engine.Tests -- --explicit only --filter-trait "Live=true" --filter-class Drover.Engine.Tests.Sandboxes.DockerComputerLiveTests</c>.
/// </para>
/// </summary>
[Trait("Live", "true")]
public sealed class DockerComputerLiveTests(PostgresServer postgres)
{
    #region Private Fields

    private const string EnableVariable = "DROVER_TEST_DOCKER";

    private const string EndpointVariable = "DROVER_TEST_DOCKER_ENDPOINT";

    private const string ImageVariable = "DROVER_TEST_DOCKER_IMAGE";

    private const string DesktopImageVariable = "DROVER_TEST_DOCKER_DESKTOP_IMAGE";

    private const string ScreenshotFolderVariable = "DROVER_TEST_SCREENSHOT_DIR";

    /// <summary>A command that prints the sandbox's display, or <c>none</c> in a sandbox without a screen.</summary>
    private const string Display = "echo \"${DISPLAY:-none}\"";

    #endregion

    #region Public Methods

    [Fact(Explicit = true)]
    public async Task A_bot_sees_and_drives_its_docker_desktop_and_the_display_returns_after_pause_and_resume()
    {
        Environment.GetEnvironmentVariable(EnableVariable).Should().Be("1", $"set {EnableVariable}=1 to run against a real Docker engine");
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "computer_screenshot")],
            [new ToolCallOutput("c2", "computer_click", """{"x":440,"y":744}""")],
            [new ToolCallOutput("c3", "computer_type", """{"text":"echo drover-$((6*7))"}""")],
            [new ToolCallOutput("c4", "computer_key", """{"keys":["enter"]}""")],
            [new ToolCallOutput("c5", "computer_screenshot")],
            [new TextOutput("The terminal printed drover-42.")]);
        await using var world = await RunWorld.Create(
            postgres,
            script,
            everyHost: services =>
            {
                services.AddDockerSandboxProvider(
                    options =>
                    {
                        options.Endpoint = Environment.GetEnvironmentVariable(EndpointVariable) ?? "unix:///var/run/docker.sock";
                        options.Image = Environment.GetEnvironmentVariable(ImageVariable) ?? options.Image;
                        options.DesktopImage = Environment.GetEnvironmentVariable(DesktopImageVariable) ?? options.DesktopImage;
                    },
                    _ => LocalEngineHandler());
                services.AddSandboxTools();
            });
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            bot.SandboxPolicy = SandboxPolicy.Private;
            bot.SandboxSettings = new SandboxSettings { Network = NetworkAccess.Off, IdleTimeoutMinutes = 5, Desktop = true };
            var model = await db.ModelCatalog.SingleAsync(RunWorld.Token);
            model.Capabilities = new ModelCapabilities { Vision = true };
            return true;
        });

        foreach (var tool in ComputerTools.Names)
        {
            await world.Grant(tool, GrantEffect.Allow);
        }

        var host = world.StartHost();
        var control = host.Services.GetRequiredService<SandboxControlService>();
        var (space, person, botId) = (world.SpaceId, world.UserId, world.BotId);

        try
        {
            var runId = await world.Post(await world.NewThread(), "Open a terminal on the desktop and run a command in it.");
            var run = await ComputerLiveTests.WaitLong(world, runId);

            run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
            var calls = (await world.ReadToolCalls(runId)).OrderBy(call => call.StartedAt).ToList();
            calls.Select(call => call.ToolName).Should().Equal(
                "computer_screenshot", "computer_click", "computer_type", "computer_key", "computer_screenshot");
            calls.Should().OnlyContain(call => !call.IsError, string.Join("\n", calls.Select(call => call.Result?.GetRawText())));

            var images = world.Model.ImagesSeen;
            var first = images.First(seen => seen.Count == 1).Single();
            var second = images.Last(seen => seen.Count == 1).Single();
            DesktopCommands.ReadPngSize(first.Data.Span).Should().Be((1024, 768));
            DesktopCommands.ReadPngSize(second.Data.Span).Should().Be((1024, 768));
            first.Data.Span.SequenceEqual(second.Data.Span).Should().BeFalse("a terminal opened and printed what was typed");

            var row = await LiveRow(world);
            Note($"Run {runId} completed; docker desktop sandbox {row.ProviderSandboxId}");

            (await control.Pause(space, person, botId, RunWorld.Token)).Value!.State.Should().Be("paused");
            (await control.Resume(space, person, botId, RunWorld.Token)).Value!.State.Should().Be("running");

            var third = await control.Screen(space, person, botId, RunWorld.Token);
            third.Problem.Should().BeNull("the display starts again after the container's programs ended");
            DesktopCommands.ReadPngSize(third.Value!.Png).Should().Be((1024, 768));
            third.Value.Png.AsSpan().SequenceEqual(second.Data.Span).Should().BeFalse("the terminal that was open is gone after a stop");
            Keep(first, second, third.Value.Png);
            Note($"After pause and resume the display answered with a screenshot of {third.Value.Png.Length} bytes");
        }
        finally
        {
            await ComputerLiveTests.DestroyCreated(world, host);
        }
    }

    [Fact(Explicit = true)]
    public async Task A_plain_command_finds_the_screen_running_in_a_new_docker_desktop_sandbox_and_after_a_resume()
    {
        Environment.GetEnvironmentVariable(EnableVariable).Should().Be("1", $"set {EnableVariable}=1 to run against a real Docker engine");
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel([new TextOutput("Unused.")]),
            everyHost: services =>
            {
                services.AddDockerSandboxProvider(
                    options =>
                    {
                        options.Endpoint = Environment.GetEnvironmentVariable(EndpointVariable) ?? "unix:///var/run/docker.sock";
                        options.Image = Environment.GetEnvironmentVariable(ImageVariable) ?? options.Image;
                        options.DesktopImage = Environment.GetEnvironmentVariable(DesktopImageVariable) ?? options.DesktopImage;
                    },
                    _ => LocalEngineHandler());
                services.AddSandboxTools();
            });
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            bot.SandboxPolicy = SandboxPolicy.Private;
            bot.SandboxSettings = new SandboxSettings { Network = NetworkAccess.Off, IdleTimeoutMinutes = 5, Desktop = true };
            return true;
        });
        var host = world.StartHost();
        var broker = host.Services.GetRequiredService<SandboxBroker>();
        var control = host.Services.GetRequiredService<SandboxControlService>();
        const string ScreenCheck = "echo \"DISPLAY=$DISPLAY\"; DISPLAY=:0 xdotool getdisplaygeometry; xdotool getdisplaygeometry; pgrep -x xfce4-session >/dev/null && echo session-running";

        try
        {
            var made = await broker.Run(Call(world, host, world.BotId), null, ScreenCheck, null, null, RunWorld.Token);
            Note($"Right after the sandbox was made, with no screen action: exit {made.ExitCode}, stdout:\n{made.Stdout}stderr:\n{made.Stderr}");
            made.ExitCode.Should().Be(0, made.Stderr);
            made.Stdout.Should().Be("DISPLAY=:0\n1024 768\n1024 768\nsession-running\n", "the screen started with the sandbox");

            (await control.Pause(world.SpaceId, world.UserId, world.BotId, RunWorld.Token)).Value!.State.Should().Be("paused");
            (await control.Resume(world.SpaceId, world.UserId, world.BotId, RunWorld.Token)).Value!.State.Should().Be("running");
            var resumed = await broker.Run(Call(world, host, world.BotId), null, ScreenCheck, null, null, RunWorld.Token);
            Note($"After a pause and a resume, with no screen action: exit {resumed.ExitCode}, stdout:\n{resumed.Stdout}stderr:\n{resumed.Stderr}");
            resumed.ExitCode.Should().Be(0, resumed.Stderr);
            resumed.Stdout.Should().Be("DISPLAY=:0\n1024 768\n1024 768\nsession-running\n", "the screen started again with the resume");
        }
        finally
        {
            await ComputerLiveTests.DestroyCreated(world, host);
        }
    }

    [Fact(Explicit = true)]
    public async Task Shared_docker_sandboxes_take_their_screen_from_the_owner_and_a_named_members_own_from_the_member()
    {
        Environment.GetEnvironmentVariable(EnableVariable).Should().Be("1", $"set {EnableVariable}=1 to run against a real Docker engine");
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel([new TextOutput("Unused.")]),
            everyHost: services =>
            {
                services.AddDockerSandboxProvider(
                    options =>
                    {
                        options.Endpoint = Environment.GetEnvironmentVariable(EndpointVariable) ?? "unix:///var/run/docker.sock";
                        options.Image = Environment.GetEnvironmentVariable(ImageVariable) ?? options.Image;
                        options.DesktopImage = Environment.GetEnvironmentVariable(DesktopImageVariable) ?? options.DesktopImage;
                    },
                    _ => LocalEngineHandler());
                services.AddSandboxTools();
            });
        var (subtreeMember, lender, borrower) = await ShareTwoWays(world);
        var host = world.StartHost();
        var broker = host.Services.GetRequiredService<SandboxBroker>();

        try
        {
            var shot = await broker.Screenshot(Call(world, host, subtreeMember), RunWorld.Token);
            var inShared = await broker.Run(Call(world, host, borrower), "lender", Display, null, null, RunWorld.Token);
            var inOwn = await broker.Run(Call(world, host, borrower), null, Display, null, null, RunWorld.Token);
            var ownShot = await broker.Screenshot(Call(world, host, borrower), RunWorld.Token);
            var lendersScreen = () => broker.Screenshot(Call(world, host, lender), RunWorld.Token);

            DesktopCommands.ReadPngSize(shot.Png).Should().Be((1024, 768), "a member with Desktop off sees its subtree owner's screen");
            inShared.Stdout.Trim().Should().Be("none", "the lender's Desktop is off, whatever the borrower says");
            inOwn.Stdout.Trim().Should().Be(":0", "the borrower's own sandbox follows its own Desktop");
            DesktopCommands.ReadPngSize(ownShot.Png).Should().Be((1024, 768));
            (await lendersScreen.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("has no screen");
            (await world.Read(db => db.Sandboxes.CountAsync(sandbox => sandbox.ProviderSandboxId != string.Empty, RunWorld.Token)))
                .Should().Be(3, "one container for the subtree share, one for the lender and one for the borrower");
            Note($"Subtree member screenshot {shot.Png.Length} bytes; lender DISPLAY={inShared.Stdout.Trim()}; borrower DISPLAY={inOwn.Stdout.Trim()}");
        }
        finally
        {
            await ComputerLiveTests.DestroyCreated(world, host);
        }
    }

    #endregion

    #region Test Setup

    /// <summary>
    /// The world's bot shares its sandbox with its subtree and has Desktop on, with a member beneath it whose Desktop is
    /// off; a top bot @lender shares by name with Desktop off, with @borrower, whose Desktop is on. Returns the member,
    /// the lender and the borrower.
    /// </summary>
    private static Task<(Guid Member, Guid Lender, Guid Borrower)> ShareTwoWays(RunWorld world) =>
        world.Read(async db =>
        {
            var owner = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            owner.SandboxPolicy = SandboxPolicy.Subtree;
            owner.SandboxSettings = new SandboxSettings { Network = NetworkAccess.Off, IdleTimeoutMinutes = 5, Desktop = true };
            var member = LiveBot(world, "member", SandboxPolicy.Private, desktop: false, owner.Id);
            var lender = LiveBot(world, "lender", SandboxPolicy.Named, desktop: false, parentId: null);
            var borrower = LiveBot(world, "borrower", SandboxPolicy.Private, desktop: true, parentId: null);
            db.Bots.AddRange(member, lender, borrower);
            db.BotAncestors.AddRange(
                new BotAncestor { AncestorBotId = member.Id, DescendantBotId = member.Id, Distance = 0 },
                new BotAncestor { AncestorBotId = owner.Id, DescendantBotId = member.Id, Distance = 1 },
                new BotAncestor { AncestorBotId = lender.Id, DescendantBotId = lender.Id, Distance = 0 },
                new BotAncestor { AncestorBotId = borrower.Id, DescendantBotId = borrower.Id, Distance = 0 });
            db.BotSandboxShares.Add(new BotSandboxShare { BotId = lender.Id, SharedWithBotId = borrower.Id });
            return (member.Id, lender.Id, borrower.Id);
        });

    private static Bot LiveBot(RunWorld world, string handle, SandboxPolicy policy, bool desktop, Guid? parentId) =>
        new()
        {
            Name = handle,
            Handle = handle,
            ModelConnectionId = world.ConnectionId,
            Model = "scripted",
            ParentBotId = parentId,
            Depth = parentId is null ? 0 : 1,
            SandboxPolicy = policy,
            SandboxSettings = new SandboxSettings { Network = NetworkAccess.Off, IdleTimeoutMinutes = 5, Desktop = desktop },
        };

    /// <summary>A tool call of the bot in a run of the world's person, made directly, outside any model step.</summary>
    private static BuiltinToolCall Call(RunWorld world, EngineHost host, Guid botId) =>
        new(
            JsonElement.Parse("{}"),
            botId,
            Guid.CreateVersion7(),
            Guid.CreateVersion7(),
            host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId),
            _ => Task.CompletedTask,
            () => Task.CompletedTask,
            _ => { });

    private static async Task<Sandbox> LiveRow(RunWorld world) =>
        await world.Read(db => db.Sandboxes.AsNoTracking().SingleAsync(sandbox => sandbox.ProviderSandboxId != string.Empty, RunWorld.Token));

    private static void Keep(ModelData first, ModelData second, byte[] third)
    {
        if (Environment.GetEnvironmentVariable(ScreenshotFolderVariable) is not { Length: > 0 } folder)
        {
            return;
        }

        Directory.CreateDirectory(folder);
        File.WriteAllBytes(Path.Combine(folder, "docker-computer-live-1.png"), first.Data.ToArray());
        File.WriteAllBytes(Path.Combine(folder, "docker-computer-live-2.png"), second.Data.ToArray());
        File.WriteAllBytes(Path.Combine(folder, "docker-computer-live-3.png"), third);
        Note($"Screenshots kept in {folder}");
    }

    /// <summary>The live run reaches a local engine, so its handler is not the server's outbound-checked one.</summary>
#pragma warning disable RS0030
    private static HttpClientHandler LocalEngineHandler() => new();
#pragma warning restore RS0030

    private static void Note(string message) => TestContext.Current.SendDiagnosticMessage(message);

    #endregion
}
