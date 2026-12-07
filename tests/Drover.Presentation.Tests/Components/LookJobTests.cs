namespace Drover.Presentation.Tests.Components;

/// <summary>
/// The retired animated look workflow, against a stand-in server: the server makes it, and the page only
/// starts it, follows it, and keeps or discards what was made. Every name and value is made up.
/// </summary>
public sealed class LookJobTests : WorkspaceTest
{
    #region Private Fields

    private static readonly Guid connectionId = Guid.Parse("0196f1a0-0000-7000-8000-000000000003");

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-000000000004");

    private static readonly Guid jobId = Guid.Parse("0196f1a0-0000-7000-8000-000000000007");

    private static readonly Guid sheetId = Guid.Parse("0196f1a0-0000-7000-8000-000000000008");

    private static readonly Guid stillId = Guid.Parse("0196f1a0-0000-7000-8000-000000000009");

    private static readonly string bot = $"/api/spaces/{SpaceId}/bots/{botId}";

    private static readonly SpriteSheetBody sheet = new(
        64,
        64,
        new Dictionary<string, IReadOnlyList<SpriteFrameBody>> { [BotLookStates.Rest] = [new(0, 500)] });

    private static readonly BotLookModel copies =
        new(connectionId, "picture-two", "Sample picture two", "Sample connection") { KeepsPicture = true };

    private static readonly BotLookModel draws =
        new(connectionId, "picture-one", "Sample picture one", "Sample connection");

    private readonly FakeTimeProvider time = new();

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_retained_workflow_can_explicitly_refresh_and_follow_a_legacy_job()
    {
        Server.AnswerInTurn(
            "GET",
            $"{bot}/look/animation/job",
            Job(LookJobStatuses.Working, LookJobSteps.Drawing),
            Job(LookJobStatuses.Working, LookJobSteps.Building),
            Ready("The model did not draw usable poses, so this look moves the picture instead."));
        var (editor, look, api) = await Open(null);

        await look.Load();

        look.Mode.Should().Be(LookSectionViewModel.Character);
        Server.Sent("GET", $"{bot}/look/animation/job").Should().BeEmpty();
        await look.Refresh();
        look.Mode.Should().Be(LookSectionViewModel.Animated);
        look.MakingAnimation.Should().BeTrue();
        look.MakingStep.Should().Be("Drawing the poses");
        look.MakingStepNumber.Should().Be(2);
        look.Summary.Should().Be("Character");
        Server.Sent("POST", $"{bot}/look/animation").Should().BeEmpty("the page only watches work it did not start");

        await Follow(() => look.LookReady);

        look.MakingAnimation.Should().BeFalse();
        look.ReadySheet.Should().BeEquivalentTo(sheet);
        look.ReadySheetAddress.Should().Be(api.FileAddress(SpaceId, sheetId));
        look.ReadyNote.Should().StartWith("The model did not draw usable poses");
        editor.Draft!.Avatar.SheetFileId.Should().BeNull("the bot keeps its look until the new one is accepted");
    }

    [Fact]
    public async Task Starting_from_a_description_asks_the_server_once_and_accepting_changes_the_bot_without_a_save()
    {
        Server.Answer("GET", $"{bot}/look/animation/job", HttpStatusCode.NoContent);
        Server.Answer("POST", $"{bot}/look/animation", Job(LookJobStatuses.Working, LookJobSteps.Waiting), HttpStatusCode.Accepted);
        var (editor, look, _) = await Open(null);
        await look.Load();
        look.ChooseMode(LookSectionViewModel.Animated);
        look.ImageModel.Should().Be(copies, "a model that keeps the picture is the first choice");
        look.CanStartFromDescription.Should().BeFalse("there is nothing to draw yet");
        look.Description = "A made-up brass robot";

        await look.StartFromDescription();

        JsonSerializer.Deserialize<StartLookJobRequest>(Server.Sent("POST", $"{bot}/look/animation").Single(), JsonSerializerOptions.Web)
            .Should().BeEquivalentTo(new StartLookJobRequest("A made-up brass robot", null, null)
            {
                ConnectionId = copies.ConnectionId,
                Model = copies.Model,
            });
        look.MakingStep.Should().Be("Waiting for its turn");
        look.CanChooseImageModel.Should().BeFalse("the model cannot change under a look being made");

        Server.Answer("GET", $"{bot}/look/animation/job", Ready(null));
        await Follow(() => look.LookReady);
        var kept = new BotAvatarBody(null, stillId, sheetId, sheet);
        Server.Answer("POST", $"{bot}/look/animation/job/accept", Detail(kept));

        await look.AcceptAnimation();

        look.LookReady.Should().BeFalse();
        look.HasAnimation.Should().BeTrue();
        editor.Draft!.Avatar.Should().BeEquivalentTo(kept);
        editor.Dirty.Should().BeFalse("the server already stores the accepted look");
        look.Summary.Should().Be("Picture");
    }

    [Fact]
    public async Task Starting_from_the_picture_says_first_when_the_model_can_only_move_it()
    {
        Server.Answer("GET", $"{bot}/look/animation/job", HttpStatusCode.NoContent);
        Server.Answer("POST", $"{bot}/look/animation", Job(LookJobStatuses.Working, LookJobSteps.Waiting), HttpStatusCode.Accepted);
        var (_, look, _) = await Open(stillId);
        await look.Load();
        look.ChooseMode(LookSectionViewModel.Animated);

        look.PictureOnlyMoves.Should().BeNull("the chosen model copies the picture");
        look.ChooseImageModel(draws);
        look.PictureOnlyMoves.Should().Be("Sample picture one cannot copy a picture, so it will only make this picture move.");
        BotLookWords.ModelChoice(draws).Should().Be("Sample picture one · Sample connection · cannot copy a picture");

        await look.StartFromPicture();

        JsonSerializer.Deserialize<StartLookJobRequest>(Server.Sent("POST", $"{bot}/look/animation").Single(), JsonSerializerOptions.Web)!
            .PictureFileId.Should().Be(stillId);
    }

    [Fact]
    public async Task Stopping_tells_the_server_and_a_failed_look_says_why()
    {
        const string Why = "The model did not draw the nine poses apart. Try again, or choose another image model.";
        Server.Answer("GET", $"{bot}/look/animation/job", Job(LookJobStatuses.Failed, LookJobSteps.Drawing) with { Problem = Why });
        Server.Answer("DELETE", $"{bot}/look/animation/job", HttpStatusCode.NoContent);
        var (_, look, _) = await Open(null);

        await look.Load();

        look.MakingAnimation.Should().BeFalse();
        look.Mode.Should().Be(LookSectionViewModel.Character, "a look that failed does not take the section over");
        await look.Refresh();
        look.LookFailed.Should().BeTrue();
        look.AnimationProblem.Should().Be(Why);

        await look.DiscardAnimation();

        Server.Sent("DELETE", $"{bot}/look/animation/job").Should().ContainSingle();
        look.AnimationProblem.Should().BeNull();
        look.LookFailed.Should().BeFalse();
    }

    [Fact]
    public async Task Coming_back_to_the_section_shows_what_the_server_finished_meanwhile()
    {
        Server.Answer("GET", $"{bot}/look/animation/job", Job(LookJobStatuses.Working, LookJobSteps.Drawing));
        var (_, look, _) = await Open(null);
        await look.Load();
        await look.Refresh();
        look.StopWatching();
        Server.Answer("GET", $"{bot}/look/animation/job", Ready(null));
        time.Advance(TimeSpan.FromMinutes(1));
        look.MakingAnimation.Should().BeTrue("nothing asks the server while the section is off screen");

        await look.Refresh();

        look.LookReady.Should().BeTrue();
        look.Summary.Should().Be("Character");
    }

    #endregion

    #region Private Methods

    private static LookJobBody Job(string status, string step) => new(jobId, status, step, DateTimeOffset.UnixEpoch);

    private static LookJobBody Ready(string? note) => Job(LookJobStatuses.Ready, LookJobSteps.Building) with
    {
        Note = note,
        SheetFileId = sheetId,
        Sheet = sheet,
        PictureFileId = stillId,
    };

    private static BotDetail Detail(BotAvatarBody avatar) => new(
        botId,
        "Scout",
        "scout",
        avatar,
        string.Empty,
        string.Empty,
        connectionId,
        "sample-default",
        new ModelSettingsBody(null, null, null, "off", false),
        new MemorySettingsBody(false, "summarization", null, null),
        "none",
        new SandboxSettingsBody("off", [], null),
        [],
        "active",
        null,
        0,
        new BuildLimitsBody(null, null),
        new RunLimitsBody(null, null, null),
        null,
        null);

    private async Task<(BotEditorViewModel Editor, LookSectionViewModel Look, DroverApi Api)> Open(Guid? pictureId)
    {
        var avatar = new BotAvatarBody(null, pictureId);
        ModelConnectionSummary connection =
            new(connectionId, "Sample connection", "venice", null, true, "connected", "sample-default", [], null, null);
        BotSummary summary =
            new(botId, "Scout", "scout", string.Empty, connectionId, "sample-default", "active", Avatar: avatar);
        Server.Answer("GET", $"{bot}/definition", Detail(avatar));
        Server.Answer("GET", $"/api/spaces/{SpaceId}/model-connections", (ModelConnectionSummary[])[connection]);
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[summary]);
        Server.Answer("GET", $"{bot}/look/options", new BotLookOffer(true, true, 4, 1024) { ImageModels = [draws, copies] });
        var api = Server.CreateApi();
        var editor = BotEditors.Make(api, Session, Navigator, Toasts);
        await editor.Open(botId, null);
        return (editor, new(editor, api, NullLogger<BotEditorViewModel>.Instance, time), api);
    }

    // The page asks again every couple of seconds. The clock is moved on until it has seen what the server answers.
    private async Task Follow(Func<bool> seen)
    {
        for (var turn = 0; turn < 400 && !seen(); turn++)
        {
            time.Advance(TimeSpan.FromSeconds(2));
            await Task.Delay(TimeSpan.FromMilliseconds(5), TestContext.Current.CancellationToken);
        }

        seen().Should().BeTrue();
    }

    #endregion
}
