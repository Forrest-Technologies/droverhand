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
