namespace Drover.Presentation.Tests.Components;

/// <summary>
/// The bot look section and the places a look is drawn, against a stand-in server: the choice of character, picture,
/// or generated options, and the words and state a pictured bot shows. Every name and value is made up.
/// </summary>
public sealed class BotLookTests : WorkspaceTest
{
    #region Private Fields

    private static readonly Guid connectionId = Guid.Parse("0196f1a0-0000-7000-8000-000000000003");

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-000000000004");

    private static readonly Guid threadId = Guid.Parse("0196f1a0-0000-7000-8000-000000000005");

    private static readonly string space = $"/api/spaces/{SpaceId}";

    #endregion

    #region Properties

    private static ModelConnectionSummary Connection { get; } =
        new(connectionId, "Sample connection", "venice", null, true, "connected", "sample-default", [], null, null);

    #endregion

    #region Public Methods

    [Fact]
    public async Task Look_card_lists_only_image_capable_models_when_choosing()
    {
        BotLookModel[] models =
        [
            new(connectionId, "picture-one", "Sample picture one", "Sample connection"),
            new(Guid.Parse("0196f1a0-0000-7000-8000-000000000006"),
                "picture-two", "Sample picture two", "Other connection"),
        ];
        Server.Answer("GET", $"{space}/bots/{botId}/look/options", new BotLookOffer(true, true, 4, 1024)
        {
            ImageModels = models,
        });
        var editor = NewEditor(Server.CreateApi(), Bot(null));
        await editor.Open(botId, "look");
        editor.IsOpen(BotEditorViewModel.LookSection).Should().BeTrue();
        await editor.LookPart.Load();
        editor.LookPart.ChooseMode(LookSectionViewModel.Picture);

        editor.LookPart.ImageModels.Should().Equal(models);
        editor.LookPart.CanChooseImageModel.Should().BeTrue();
        editor.LookPart.MadeWith.Should().Be("Made with Sample picture one");
        editor.LookPart.ChooseImageModel(models[1]);
        editor.LookPart.ImageModel.Should().Be(models[1]);
        editor.LookPart.MadeWith.Should().Be("Made with Sample picture two");
        editor.LookPart.ChooseImageModel(new(connectionId, "sample-chat", "Sample chat", "Sample connection"));
        editor.LookPart.ImageModel.Should().Be(models[1], "a chat model is not in the server's image offer");

        Server.Answer("POST", $"{space}/bots/{botId}/look/generate", new GeneratedBotLookOptions([]));
        editor.LookPart.Description = "A made-up robot";
        await editor.LookPart.GenerateOptions();
        var sent = Server.Requests.Last(request => request.Method == "POST");
        JsonSerializer.Deserialize<GenerateBotLookRequest>(sent.Body, JsonSerializerOptions.Web)!.Should().BeEquivalentTo(
            new GenerateBotLookRequest("A made-up robot", 4)
            {
                ConnectionId = models[1].ConnectionId,
                Model = models[1].Model,
                TransparentBackground = false,
            });

        editor.LookPart.TransparentBackground = true;
        await editor.LookPart.TryAgain();
        var retried = Server.Requests.Last(request => request.Method == "POST");
        JsonSerializer.Deserialize<GenerateBotLookRequest>(retried.Body, JsonSerializerOptions.Web)!
            .TransparentBackground.Should().BeTrue();
    }

    [Fact]
    public async Task A_picture_kept_with_its_background_stays_selectable_and_explains_why()
    {
        const string Note = "The background could not be removed, so the picture keeps it.";
        GeneratedBotLookOption[] options =
        [
            new("Option 1 of 2", "image/png", "AA==") { Note = Note },
            new("Option 2 of 2", "image/png", "AA=="),
        ];
        Server.Answer("GET", $"{space}/bots/{botId}/look/options", new BotLookOffer(true, true, 2, 1024));
        Server.Answer("POST", $"{space}/bots/{botId}/look/generate", new GeneratedBotLookOptions(options));
        var editor = NewEditor(Server.CreateApi(), Bot(null));
        await editor.Open(botId, "look");
        await editor.LookPart.Load();
        editor.LookPart.ChooseMode(LookSectionViewModel.Picture);
        editor.LookPart.Description = "A made-up robot";
        editor.LookPart.TransparentBackground = true;

        await editor.LookPart.GenerateOptions();

        editor.LookPart.Problem.Should().BeNull();
        editor.LookPart.Options.Should().BeEquivalentTo(options);
        editor.LookPart.PictureNote.Should().Be("Some pictures keep their backgrounds because they could not be removed.");
        editor.LookPart.Select(1);
        editor.LookPart.PictureNote.Should().BeNull();
        editor.LookPart.Select(0);
        editor.LookPart.PictureNote.Should().Be(Note);
        editor.LookPart.UseSelected();
        editor.LookPart.HasPendingPicture.Should().BeTrue();
        editor.LookPart.PictureNote.Should().BeNull();
    }

    [Theory]
    [InlineData(true, false, true)]
    [InlineData(true, true, false)]
    [InlineData(false, false, false)]
    public async Task Look_card_names_providers_to_add_only_when_no_connection_makes_images(
        bool allowed, bool hasImages, bool showsProviders)
    {
        BotLookProvider[] providers = [new("openai", "OpenAI"), new("gemini", "Google Gemini"), new("venice", "Venice")];
        Server.Answer("GET", $"{space}/bots/{botId}/look/options", new BotLookOffer(allowed, hasImages, 4, 1024)
        {
            Providers = providers,
        });
        var editor = NewEditor(Server.CreateApi(), Bot(null));
        await editor.Open(botId, null);
        await editor.LookPart.Load();
        editor.LookPart.ChooseMode(LookSectionViewModel.Picture);

        editor.LookPart.ProvidersToAdd.Should().Equal(showsProviders ? providers : []);
        editor.LookPart.ProvidersToAdd.Should().NotContain(provider => provider.Kind == "openai_signin");
        Addresses.AddModelConnection("gemini").Should().Be("/models?add=gemini");
    }

    [Fact]
    public async Task An_uploaded_picture_becomes_the_bots_look_everywhere_it_is_drawn()
    {
        var fileId = Guid.CreateVersion7();
        var marshal = Bot(fileId);
        var thread = MainThread();
        AnswerWorkspace(marshal, thread);
        var api = Server.CreateApi();
        var address = api.FileAddress(SpaceId, fileId);
        var editor = NewEditor(api, marshal);

        await editor.Open(botId, null);
        await editor.LookPart.Load();

        editor.LookPart.Mode.Should().Be(LookSectionViewModel.Picture);
        editor.PictureAddress.Should().Be(address);
        var crew = new BotListViewModel(api, Session, Navigator, Toasts, NullLogger<BotListViewModel>.Instance);
        crew.PictureOf(marshal).Should().Be(address);

        await Go("/");

        await Until(() => Talk.MainPane!.List.BotPicture.Should().Be(address));
        Talk.PictureOf(marshal).Should().Be(address);

        editor.LookPart.ChooseMode(LookSectionViewModel.Character);

        editor.LookPart.Mode.Should().Be(LookSectionViewModel.Character);
        editor.Draft!.Avatar.FileId.Should().BeNull("switching back to the character clears the picture");
        editor.PictureAddress.Should().BeNull();
    }

    [Fact]
    public async Task Generate_without_an_image_model_names_what_is_missing()
    {
        var marshal = Bot(null);
        var api = Server.CreateApi();
        Server.Answer("GET", $"{space}/bots/{botId}/look/options", new BotLookOffer(true, false, 4, 1024));
        var editor = NewEditor(api, marshal);
        await editor.Open(botId, null);
        await editor.LookPart.Load();

        editor.LookPart.ChooseMode(LookSectionViewModel.Picture);

        editor.LookPart.Offer!.HasImageModel.Should().BeFalse();
        editor.LookPart.MissingImageModel.Should().BeTrue();
        editor.LookPart.CanGenerate.Should().BeFalse("there is no model to ask for a picture");
        BotLookWords.MissingImageModel.Should().Be(
            "Generating a picture needs a model that makes images.");
        Addresses.Models.Should().Be("/models", "the sentence offers the way to connect a model");
    }

    [Fact]
    public async Task Generate_is_not_offered_when_the_server_does_not_allow_it()
    {
        var marshal = Bot(null);
        var api = Server.CreateApi();
        Server.Answer("GET", $"{space}/bots/{botId}/look/options", new BotLookOffer(false, false, 4, 1024));
        var editor = NewEditor(api, marshal);
        await editor.Open(botId, null);
        await editor.LookPart.Load();

        editor.LookPart.ChooseMode(LookSectionViewModel.Picture);

        editor.LookPart.Offer!.GenerationAllowed.Should().BeFalse();
        editor.LookPart.GenerationNotAllowed.Should().BeTrue();
        editor.LookPart.CanGenerate.Should().BeFalse("the description field and button are not shown");
        BotLookWords.GenerationNotAllowed.Should().Be(
            "This server does not allow generating pictures.");
    }

    [Fact]
    public void A_pictured_bot_shows_its_state_by_a_ring_and_in_words()
    {
        BotLookState.RingToken(AvatarState.Thinking).Should().Be("DvIon");
        BotLookState.RingToken(AvatarState.Writing).Should().Be("DvIon");
        BotLookState.RingToken(AvatarState.Tool).Should().Be("DvEmber");
        BotLookState.RingToken(AvatarState.Failed).Should().Be("DvDanger");
        BotLookState.RingToken(AvatarState.Waiting).Should().Be("DvWarn");
        BotLookState.RingToken(AvatarState.Rest).Should().BeNull("at rest there is no ring");
        BotLookState.CanShowPicture("/files/one", "/files/one").Should().BeFalse(
            "a picture that fails to load falls back to the character");
    }

    [Fact]
    public void A_pictured_bots_name_carries_its_state()
    {
        BotLookState.PictureName("Scout", AvatarState.Rest).Should().Be(
            "Scout's picture",
            "nothing is added at rest");
        BotLookState.PictureName("Scout", AvatarState.Thinking).Should().Be("Scout's picture, thinking");
        BotLookState.PictureName("Scout", AvatarState.Writing).Should().Be("Scout's picture, writing");
        BotLookState.PictureName("Scout", AvatarState.Tool).Should().Be("Scout's picture, running a tool");
        BotLookState.PictureName("Scout", AvatarState.Failed).Should().Be("Scout's picture, failed");
    }

    [Fact]
    public async Task A_saved_animated_look_opens_as_a_picture_and_keeps_its_assets_until_edited()
    {
        var stillId = Guid.Parse("0196f1a0-0000-7000-8000-000000000007");
        var sheetId = Guid.Parse("0196f1a0-0000-7000-8000-000000000008");
        var sheet = new SpriteSheetBody(64, 64, new Dictionary<string, IReadOnlyList<SpriteFrameBody>> { [BotLookStates.Rest] = [new(0, 500)] });
        var animated = Bot(stillId) with { Avatar = new BotAvatarBody(null, stillId, sheetId, sheet) };
        var editor = NewEditor(Server.CreateApi(), animated);
        await editor.Open(botId, null);
        editor.LookPart.Reset();
        editor.LookPart.Mode.Should().Be(LookSectionViewModel.Picture);
        editor.Draft!.Avatar.Should().BeEquivalentTo(animated.Avatar);
        editor.Dirty.Should().BeFalse();

        editor.LookPart.ChooseMode(LookSectionViewModel.Picture);

        editor.LookPart.HasAnimation.Should().BeFalse("a bot set to Picture is not animated once saved");
        editor.Draft.Avatar.Should().Be(new BotAvatarBody(null, stillId), "the still picture of the look stays as the picture");
        editor.Dirty.Should().BeTrue("the change is saved with the bot");

        editor.LookPart.ChooseMode(LookSectionViewModel.Animated);

        editor.Draft.Avatar.SheetFileId.Should().Be(sheetId, "nothing was saved, so the look is still there to come back to");
        editor.Dirty.Should().BeFalse();

        editor.LookPart.ChooseMode(LookSectionViewModel.Character);
        editor.LookPart.ChooseMode(LookSectionViewModel.Animated);

        editor.Draft.Avatar.Should().Be(new BotAvatarBody(null, null), "Character drops the picture and the animation");
        editor.LookPart.HasAnimation.Should().BeFalse();
    }

    [Fact]
    public void A_message_that_waits_for_the_person_shows_waiting_before_anything_else()
    {
        var asking = new ChatMessage("reply", false, string.Empty, Streaming: true) { Tools = [Call(ToolPhase.Running), Call(ToolPhase.WaitingForYou)] };
        var running = new ChatMessage("reply", false, string.Empty, Streaming: true) { Tools = [Call(ToolPhase.Running)] };

        BotLookState.Of(asking).Should().Be(AvatarState.Waiting, "nothing else happens until the person answers");
        BotLookState.Of(running).Should().Be(AvatarState.Tool);
        BotLookState.Of(new ChatMessage("reply", false, string.Empty, Streaming: true) { Reasoning = "A sample thought" }).Should().Be(AvatarState.Thinking);
        BotLookState.Of(new ChatMessage("reply", false, "Sample words", Streaming: true)).Should().Be(AvatarState.Writing);
        BotLookState.Of(new ChatMessage("reply", false, "Sample words")).Should().Be(AvatarState.Rest);
    }

    [Fact]
    public void A_timeline_lane_shows_waiting_then_what_is_live_in_it()
    {
        var step = Event(TimelineKind.Step, TimelineState.Live);
        var tool = Event(TimelineKind.Tool, TimelineState.Live);

        BotLookState.Of([step, Event(TimelineKind.Tool, TimelineState.Waiting)]).Should().Be(AvatarState.Waiting);
        BotLookState.Of([step, tool]).Should().Be(AvatarState.Tool);
        BotLookState.Of([step with { Writing = true }]).Should().Be(AvatarState.Writing);
        BotLookState.Of([step]).Should().Be(AvatarState.Thinking);
        BotLookState.Of([Event(TimelineKind.Tool, TimelineState.Done)]).Should().Be(AvatarState.Rest);
    }

    [Fact]
    public void A_bot_in_a_list_and_a_bot_handed_work_show_waiting_when_they_wait_for_the_person()
    {
        BotLookState.Of(working: true, Attention.WaitingForYou).Should().Be(AvatarState.Waiting);
        BotLookState.Of(working: true, Attention.None).Should().Be(AvatarState.Thinking);
        BotLookState.Of(working: false, Attention.New).Should().Be(AvatarState.Rest);
        DelegationWords.Head(DelegationPhase.WaitingForYou).Should().Be(AvatarState.Waiting);
    }

    [Fact]
    public void A_bot_idles_ten_minutes_after_the_last_word_and_never_in_an_empty_conversation()
    {
        var last = new DateTimeOffset(2026, 1, 1, 12, 0, 0, TimeSpan.Zero);

        BotLookState.UntilIdle(last, last.AddMinutes(4)).Should().Be(TimeSpan.FromMinutes(6));
        BotLookState.UntilIdle(last, last.AddMinutes(10)).Should().Be(TimeSpan.Zero);
        BotLookState.UntilIdle(last, last.AddHours(3)).Should().Be(TimeSpan.Zero);
        BotLookState.UntilIdle(null, last).Should().BeNull("a bot that has said nothing has nothing to rest from");
    }

    #endregion

    #region Private Methods

    private static ToolCard Call(ToolPhase phase) =>
        new(Guid.CreateVersion7(), phase, "Sample label", "Sample request", "Sample summary", "{}", true, null, null, []);

    private static TimelineEvent Event(TimelineKind kind, TimelineState state) =>
        new(Guid.CreateVersion7(), botId, kind, "Sample label", state, DateTimeOffset.UnixEpoch);

    private static BotSummary Bot(Guid? fileId) =>
        new(
            botId,
            "Scout",
            "scout",
            string.Empty,
            connectionId,
            "sample-default",
            "active",
            Avatar: new BotAvatarBody(null, fileId));

    private static ThreadSummary MainThread() =>
        new(threadId, botId, "Main", false, DateTimeOffset.UnixEpoch, null);

    private static BotDetail Detail(BotSummary bot) => new(
        bot.Id,
        bot.Name,
        bot.Handle,
        bot.Avatar!,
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

    private BotEditorViewModel NewEditor(DroverApi api, BotSummary bot)
    {
        AnswerEditor(bot);
        return BotEditors.Make(api, Session, Navigator, Toasts);
    }

    private void AnswerEditor(BotSummary bot)
    {
        Server.Answer("GET", $"{space}/bots/{botId}/definition", Detail(bot));
        Server.Answer("GET", $"{space}/model-connections", (ModelConnectionSummary[])[Connection]);
        Server.Answer("GET", $"{space}/bots", (BotSummary[])[bot]);
    }

    private void AnswerWorkspace(BotSummary bot, ThreadSummary thread)
    {
        AnswerEditor(bot);
        Server.Answer("GET", $"{space}/bots/{botId}/look/options", new BotLookOffer(true, true, 4, 1024));
        Server.Answer("GET", $"{space}/bots/{botId}/threads", (ThreadSummary[])[thread]);
        Server.Answer("PUT", $"{space}/bots/{botId}/main-thread", thread);
        Server.Answer("GET", $"{space}/threads/{threadId}", thread);
        Server.Answer("GET", $"{space}/threads/{threadId}/messages", Array.Empty<MessageResponse>());
    }

    #endregion
}
