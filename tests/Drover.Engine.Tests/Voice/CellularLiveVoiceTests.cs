namespace Drover.Engine.Tests.Voice;

public sealed class CellularLiveVoiceTests(PostgresServer postgres)
{
    #region Tests

    [Fact]
    public async Task Any_marked_live_voice_opens_without_becoming_the_space_default()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await MarkLive(world);
        var voice = new CellularVoice();
        var host = world.IdleHost(services => AddVoice(services, voice));
        var choice = new VoiceChoice(world.ConnectionId, "scripted", "verse");

        var opened = await host.Services.GetRequiredService<VoiceService>()
            .OpenCellular(world.SpaceId, world.UserId, choice, RunWorld.Token);

        opened.Problem.Should().BeNull();
        opened.Value.Should().BeSameAs(voice.Session);
        voice.Key.Should().Be(world.ModelKey);
        voice.Options.Should().NotBeNull();
        voice.Options!.Model.Should().Be("scripted");
        voice.Options.Voice.Should().Be("verse");
        voice.Options.Instructions.Should().Be(VoiceService.CellularCallInstruction);
        voice.Options.History.Should().BeEmpty();
        voice.Options.Tools.Should().BeEmpty();
        voice.Options.TranscriptionModel.Should().BeNull();
        voice.Options.SampleText.Should().BeNull();
        voice.Options.OpeningLine.Should().Contain("AI voice");

        var quiet = await host.Services.GetRequiredService<VoiceService>()
            .OpenCellular(world.SpaceId, world.UserId, choice, RunWorld.Token, announceAsAi: false);

        quiet.Problem.Should().BeNull();
        voice.Options.Instructions.Should().Be(VoiceService.CellularCallInstructionWithoutAnnouncement);
        voice.Options.Instructions.Should().NotContain("Start by saying");
        voice.Options.OpeningLine.Should().Be("Hello, I am calling on someone's behalf. Is it okay to continue?");
    }

    [Fact]
    public async Task An_unmarked_model_or_unlisted_voice_is_refused_without_fallback()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var voice = new CellularVoice();
        var host = world.IdleHost(services => AddVoice(services, voice));
        var service = host.Services.GetRequiredService<VoiceService>();

        var unmarked = await service.OpenCellular(
            world.SpaceId,
            world.UserId,
            new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token);
        await MarkLive(world);
        var unlisted = await service.OpenCellular(
            world.SpaceId,
            world.UserId,
            new VoiceChoice(world.ConnectionId, "scripted", "other"),
            RunWorld.Token);

        unmarked.Problem.Should().Match<VoiceProblem>(problem =>
            problem.Kind == VoiceProblemKind.Invalid && problem.Message.Contains("not marked", StringComparison.Ordinal));
        unlisted.Problem.Should().Be(new VoiceProblem(VoiceProblemKind.Invalid, "That voice is not offered by the chosen live model."));
        unmarked.Value.Should().BeNull();
        unlisted.Value.Should().BeNull();
        voice.Opened.Should().Be(0);
    }

    [Fact]
    public async Task Provider_failure_is_sanitized_as_a_voice_problem()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await MarkLive(world);
        var voice = new CellularVoice
        {
            Failure = new ModelProviderException(ModelFailure.Unreachable, "The voice provider is unavailable."),
        };
        var host = world.IdleHost(services => AddVoice(services, voice));

        var opened = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId,
            world.UserId,
            new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token);

        opened.Value.Should().BeNull();
        opened.Problem.Should().Be(new VoiceProblem(VoiceProblemKind.Provider, "The voice provider is unavailable."));
    }

    [Fact]
    public async Task Active_bot_resolves_its_available_live_voice_or_an_available_named_voice()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await MarkLive(world);
        await world.Transact(async services =>
        {
            var bot = await services.GetRequiredService<BotRepository>().FindBot(world.BotId, RunWorld.Token);
            bot!.Voice = new BotVoice { Live = new VoiceChoice(world.ConnectionId, "scripted", "alloy") };
            return true;
        });
        var voice = new CellularVoice();
        var host = world.IdleHost(services => AddVoice(services, voice));
        var service = host.Services.GetRequiredService<VoiceService>();

        var defaultVoice = await service.ResolveCellular(
            world.SpaceId,
            world.UserId,
            world.BotId,
            voice: null,
            RunWorld.Token);
        var namedVoice = await service.ResolveCellular(
            world.SpaceId,
            world.UserId,
            world.BotId,
            "verse",
            RunWorld.Token);
        var missingVoice = await service.ResolveCellular(
            world.SpaceId,
            world.UserId,
            world.BotId,
            "missing",
            RunWorld.Token);

        defaultVoice.Should().Be(new VoiceChoice(world.ConnectionId, "scripted", "alloy"));
        namedVoice.Should().Be(new VoiceChoice(world.ConnectionId, "scripted", "verse"));
        missingVoice.Should().BeNull();
    }

    [Fact]
    public async Task Approved_call_task_and_transcription_are_given_to_the_live_voice()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await world.Transact(async services =>
        {
            var entry = await services.GetRequiredService<DroverDbContext>().ModelCatalog
                .SingleAsync(model => model.ModelConnectionId == world.ConnectionId && model.Model == "scripted", RunWorld.Token);
            entry.Capabilities = entry.Capabilities with
            {
                RealtimeVoice = true,
                SpeechToText = true,
                VoiceSetByOperator = true,
            };
            return true;
        });
        var voice = new CellularVoice();
        var host = world.IdleHost(services => AddVoice(services, voice));
        var request = new PlacePhoneCallRequest(
            "+12025550100",
            "Ask whether the repair is ready for pickup.",
            "verse",
            FirstSentence: "I am calling about the repair.");

        var opened = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId,
            world.UserId,
            new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token,
            request);

        opened.Problem.Should().BeNull();
        voice.Options!.Instructions.Should().Contain(request.Task);
        voice.Options.Instructions.Should().Contain(request.FirstSentence);
        voice.Options.Instructions.Should().Contain("AI voice");
        voice.Options.Tools.Should().ContainSingle().Which.Name.Should().Be("end_call");
        voice.Options.OpeningLine.Should().Contain("AI assistant");
        voice.Options.Instructions.Should().Contain("Wait for agreement").And.Contain("immediately invoke end_call");
        voice.Options.TranscriptionModel.Should().Be("scripted");
        voice.Options.OpeningLine.Should().Contain("Is now a good time?");

        var direct = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId, world.UserId, new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token, request, priorConsent: true);

        direct.Problem.Should().BeNull();
        voice.Options.OpeningLine.Should().Contain("AI assistant").And.Contain(request.FirstSentence).And.NotContain("?");
        voice.Options.Instructions.Should().Contain("Do not ask for permission").And.NotContain("Wait for agreement");
        voice.Options.Instructions.Should().Contain("asks to stop");

        var blank = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId, world.UserId, new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token, request with { FirstSentence = "   " }, priorConsent: true);

        blank.Problem.Should().BeNull();
        voice.Options.OpeningLine.Should().Be("Hi, I’m an AI assistant. Thanks for taking my call.");

        var quiet = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId, world.UserId, new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token, request, announceAsAi: false);

        quiet.Problem.Should().BeNull();
        voice.Options.OpeningLine.Should().Be("Hi. Is now a good time?");
        voice.Options.Instructions.Should().Contain(request.Task).And.Contain(request.FirstSentence)
            .And.Contain("Answer honestly").And.Contain("Wait for agreement")
            .And.NotContain("introduces you");

        var quietDirect = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId, world.UserId, new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token, request, priorConsent: true, announceAsAi: false);

        quietDirect.Problem.Should().BeNull();
        voice.Options.OpeningLine.Should().Be($"Hi. {request.FirstSentence}");
        voice.Options.Instructions.Should().Contain("Do not ask for permission").And.NotContain("introduces you");
        voice.Options.Instructions.Should().Contain("Only identify yourself as AI if asked");
    }

    [Theory]
    [InlineData(false, "Hi, I’m an AI assistant calling about the repair.")]
    [InlineData(true, "This is Atlas, Steven’s AI assistant.")]
    [InlineData(true, "I am an AI assistant.")]
    [InlineData(true, "Hi, I'm calling as Steven's AI assistant about the repair.")]
    [InlineData(true, "Hi, I'm calling on behalf of Steven as an AI.")]
    [InlineData(true, "Hi, this is Astra — Steven's personal AI.")]
    [InlineData(true, "Hi, this is Astra the AI assistant.")]
    [InlineData(true, "Hi, this is Drover Hand, an AI.")]
    [InlineData(true, "Hi, this is Steven Forrest's AI.")]
    [InlineData(false, "Hi, this is an automated call for Steven.")]
    [InlineData(true, "Hi, I'm an automated voice assistant.")]
    [InlineData(true, "Hi, I'm a virtual AI assistant.")]
    [InlineData(true, "Hi, I'm a digital assistant calling for Steven.")]
    [InlineData(true, "Hi, I'm a bot calling for Steven.")]
    [InlineData(true, "Hey, I'm his AI calling about dinner.")]
    [InlineData(true, "An AI calling on behalf of Steven.")]
    [InlineData(true, "You're on the phone with an AI.")]
    public async Task A_custom_introduction_cannot_restore_the_announcement_after_the_phone_turns_it_off(
        bool priorConsent, string firstSentence)
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await MarkLive(world);
        var voice = new CellularVoice();
        var host = world.IdleHost(services => AddVoice(services, voice));
        var request = new PlacePhoneCallRequest("+12025550100", "Ask about the repair.", "verse", FirstSentence: firstSentence);

        var result = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId, world.UserId, new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token, request, priorConsent, announceAsAi: false);

        result.Problem.Should().BeNull();
        voice.Options!.OpeningLine.Should().Be(priorConsent ? "Hi. Thanks for taking my call." : "Hi. Is now a good time?");
        voice.Options.Instructions.Should().NotContain(firstSentence).And.Contain(request.Task);
    }

    [Theory]
    [InlineData("Introduce yourself as Steven's AI assistant and ask what time dinner is.", "Ask what time dinner is.")]
    [InlineData("Call Mom as Steven's AI assistant and ask if she needs anything from the store.", "Call Mom and ask if she needs anything from the store.")]
    [InlineData("You are Astra, Steven's AI assistant. Ask if the car is ready.", "Ask if the car is ready.")]
    [InlineData("Tell them you are an AI calling for Steven, then confirm the 3pm appointment.", "Confirm the 3pm appointment.")]
    [InlineData("Let them know this is an automated call from Steven. Ask when they close today.", "Ask when they close today.")]
    public async Task Task_self_introductions_are_stripped_when_announcements_are_off(string rawTask, string expectedTask)
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await MarkLive(world);
        var voice = new CellularVoice();
        var host = world.IdleHost(services => AddVoice(services, voice));
        var request = new PlacePhoneCallRequest("+12025550100", rawTask, "verse");

        var result = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId, world.UserId, new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token, request, priorConsent: true, announceAsAi: false);

        result.Problem.Should().BeNull();
        voice.Options!.Instructions.Should().Contain(expectedTask);
        voice.Options.Instructions.Should().NotContain(rawTask);
        voice.Options.Instructions.Should().Contain("Do not say \"AI\"");
    }

    [Fact]
    public async Task Turning_announcements_off_keeps_legitimate_AI_topics_and_sanitizes_guidance()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await MarkLive(world);
        var voice = new CellularVoice();
        var host = world.IdleHost(services => AddVoice(services, voice));
        var request = new PlacePhoneCallRequest(
            "+12025550100",
            "Ask if the AI conference starts at nine.",
            "verse",
            FirstSentence: "Hi, I'm calling about the AI conference.");

        var result = await host.Services.GetRequiredService<VoiceService>().OpenCellular(
            world.SpaceId, world.UserId, new VoiceChoice(world.ConnectionId, "scripted", "verse"),
            RunWorld.Token, request, priorConsent: true, announceAsAi: false);

        result.Problem.Should().BeNull();
        voice.Options!.OpeningLine.Should().Be("Hi, I'm calling about the AI conference.");
        voice.Options.Instructions.Should().Contain("Ask if the AI conference starts at nine.");
        VoiceService.SanitizeCellularGuidance("Tell them you are Steven's AI assistant and ask about Tuesday.")
            .Should().Be("Ask about Tuesday.");
        VoiceService.SanitizeCellularGuidance("Introduce yourself as an AI.").Should().BeNull();
    }

    #endregion

    #region Setup

    private static void AddVoice(IServiceCollection services, CellularVoice voice)
    {
        services.AddSingleton(new ServerVoiceOptions());
        services.AddSingleton<IRealtimeVoice>(voice);
        services.AddSingleton<VoiceService>();
    }

    private static Task<bool> MarkLive(RunWorld world) =>
        world.Transact(async services =>
        {
            var entry = await services.GetRequiredService<DroverDbContext>().ModelCatalog
                .SingleAsync(model => model.ModelConnectionId == world.ConnectionId && model.Model == "scripted", RunWorld.Token);
            entry.Capabilities = entry.Capabilities with { RealtimeVoice = true, VoiceSetByOperator = true };
            return true;
        });

    #endregion

    #region Test Doubles

    private sealed class CellularVoice : IRealtimeVoice
    {
        #region Properties

        public string Kind => ScriptedModelProvider.ConnectionKind;

        public Uri? FixedAddress { get; } = new("https://cellular-voice.example.test/v1/");

        public IReadOnlyList<VoiceOption> Voices { get; } = [new("alloy", "Alloy"), new("verse", "Verse")];

        public CellularSession Session { get; } = new();

        public ModelProviderException? Failure { get; init; }

        public RealtimeVoiceOptions? Options { get; private set; }

        public string? Key { get; private set; }

        public int Opened { get; private set; }

        #endregion

        #region Interface Implementations

        public IReadOnlyList<VoiceOption> ListVoices(string model) => Voices;

        public Task<IRealtimeVoiceSession> Open(
            ModelEndpoint connection,
            string? apiKey,
            RealtimeVoiceOptions options,
            CancellationToken cancellationToken)
        {
            Opened++;
            Key = apiKey;
            Options = options;
            return Failure is null
                ? Task.FromResult<IRealtimeVoiceSession>(Session)
                : throw Failure;
        }

        #endregion
    }


    private sealed class CellularSession : IRealtimeVoiceSession
    {
        #region Interface Implementations

        public ValueTask SendAudio(ReadOnlyMemory<byte> samples, CancellationToken cancellationToken) =>
            ValueTask.CompletedTask;

        public ValueTask Interrupt(int heardMilliseconds, CancellationToken cancellationToken) =>
            ValueTask.CompletedTask;

        public ValueTask Report(string workId, string text, CancellationToken cancellationToken) =>
            ValueTask.CompletedTask;

        public async IAsyncEnumerable<RealtimeVoiceEvent> Read(
            [EnumeratorCancellation] CancellationToken cancellationToken)
        {
            await Task.CompletedTask;
            yield break;
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;

        #endregion
    }

    #endregion
}
