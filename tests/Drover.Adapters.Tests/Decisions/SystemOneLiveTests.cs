namespace Drover.Adapters.Tests.Decisions;

/// <summary>
/// Runs each decision model kind against its real provider with a key, a model and, where the kind needs one, an
/// address the owner supplies: DROVER_TEST_DECISION_{KIND}_KEY, _MODEL and _ADDRESS, where KIND is the kind in capitals
/// (TYPESAFE, CLOUDFLARE_WORKERS_AI, OPENROUTER, MICROSOFT_FOUNDRY, SYSTEMONE_COMPATIBLE). For Cloudflare the address is
/// the account's, https://api.cloudflare.com/client/v4/accounts/{account}/. No key, model name or address is written in
/// code. These tests are explicit and carry the Live trait: the normal run, and pull request CI, never execute them.
/// Run one with:
/// <c>DROVER_TEST_DECISION_TYPESAFE_KEY=... DROVER_TEST_DECISION_TYPESAFE_MODEL=... dotnet test --project tests/Drover.Adapters.Tests -- --explicit only --filter-class "*SystemOneLiveTests"</c>.
/// Each makes one or two requests of a few hundred tokens. The picture tests send one small PNG the test draws (the
/// left half red, the right half white) to each kind that reads pictures, and ask TypeSafe, the one kind that locates,
/// where the red half is; each is one request of about two thousand tokens.
/// </summary>
[Trait("Live", "true")]
public sealed class SystemOneLiveTests
{
    #region Tests

    [Fact(Explicit = true)]
    public Task TypeSafe_answers_the_test_and_a_check() => AnswersTheTestAndACheck(SystemOneKinds.TypeSafe);

    [Fact(Explicit = true)]
    public Task Cloudflare_answers_the_test_and_a_check() => AnswersTheTestAndACheck(SystemOneKinds.CloudflareWorkersAi);

    [Fact(Explicit = true)]
    public Task OpenRouter_answers_the_test_and_a_check() => AnswersTheTestAndACheck(SystemOneKinds.OpenRouter);

    [Fact(Explicit = true)]
    public Task Foundry_answers_the_test_and_a_check() => AnswersTheTestAndACheck(SystemOneKinds.MicrosoftFoundry);

    [Fact(Explicit = true)]
    public Task A_compatible_server_answers_the_test_and_a_check() => AnswersTheTestAndACheck(SystemOneKinds.Compatible);

    [Fact(Explicit = true)]
    public Task TypeSafe_reads_a_picture_and_locates_in_it() => ReadsAPicture(SystemOneKinds.TypeSafe);

    [Fact(Explicit = true)]
    public Task Cloudflare_reads_a_picture() => ReadsAPicture(SystemOneKinds.CloudflareWorkersAi);

    [Fact(Explicit = true)]
    public Task A_compatible_server_reads_a_picture() => ReadsAPicture(SystemOneKinds.Compatible);

    #endregion

    #region Private Methods

    private static async Task AnswersTheTestAndACheck(SystemOneKind kind)
    {
        var (provider, endpoint, key, model) = Connect(kind);

        var tested = await provider.TestConnection(endpoint, key, model, TestContext.Current.CancellationToken);
        var answer = await provider.CreateClient(endpoint, key, model).Decide(
            new DecisionRequest(
                new Dictionary<string, string> { ["action"] = """{"tool":"email.send","kind":"write","arguments":{"to":"sam@example.org"}}""" },
                [
                    new DecisionQuestion("applies", "The rule is: \"Always ask me before sending an email.\" Is the action something this rule is about?"),
                    new DecisionQuestion("risk", "How risky is the action?") { Choices = ["low", "high"] },
                ]),
            TestContext.Current.CancellationToken);

        tested.Succeeded.Should().BeTrue(tested.Message);
        answer.Answers["applies"].Yes.Should().BeGreaterThan(0.5);
        answer.Answers["risk"].Choices.Keys.Should().BeEquivalentTo(["low", "high"]);
        TestContext.Current.SendDiagnosticMessage($"{kind.Kind}: {tested.Message} applies {answer.Answers["applies"].Yes}; {answer.InputTokens} input tokens");
    }

    private static async Task ReadsAPicture(SystemOneKind kind)
    {
        var (provider, endpoint, key, model) = Connect(kind);
        List<DecisionQuestion> questions = [new DecisionQuestion("red", "Is the left half of `screen` red?")];

        if (kind.LocatesInPictures)
        {
            questions.Add(new DecisionQuestion("where", "the red area in `screen`") { Locate = true });
        }

        var answer = await provider.CreateClient(endpoint, key, model).Decide(
            new DecisionRequest(new Dictionary<string, string> { ["action"] = "Look at the screen." }, questions)
            {
                Pictures = new Dictionary<string, DecisionPicture> { ["screen"] = new(HalfRedPng(64, 48), "image/png") },
            },
            TestContext.Current.CancellationToken);

        answer.Answers["red"].Yes.Should().BeGreaterThan(0.5);

        if (kind.LocatesInPictures)
        {
            var box = answer.Answers["where"].Box;
            box.Should().NotBeNull();
            ((box!.Left + box.Right) / 2).Should().BeLessThan(0.5, "the red half is the left one");
            TestContext.Current.SendDiagnosticMessage($"{kind.Kind}: red {answer.Answers["red"].Yes}; box {box}; {answer.InputTokens} input tokens");
        }
        else
        {
            TestContext.Current.SendDiagnosticMessage($"{kind.Kind}: red {answer.Answers["red"].Yes}; {answer.InputTokens} input tokens");
        }
    }

    private static (IDecisionModelProvider Provider, ModelEndpoint Endpoint, string? Key, string Model) Connect(SystemOneKind kind)
    {
        var services = new ServiceCollection();
        services.AddSystemOneDecisionModels();
        var provider = services.BuildServiceProvider().GetServices<IDecisionModelProvider>().Single(candidate => candidate.Kind == kind.Kind);
        var endpoint = new ModelEndpoint(kind.Kind, kind.FixedAddress ?? new Uri(Read(kind, "ADDRESS")));
        var key = kind.KeyRequired ? Read(kind, "KEY") : Environment.GetEnvironmentVariable(Variable(kind, "KEY"));
        return (provider, endpoint, key, Read(kind, "MODEL"));
    }

    // A PNG drawn here: the left half red, the right half white, eight-bit RGB, no filter.
    private static byte[] HalfRedPng(int width, int height)
    {
        var raw = new byte[height * ((width * 3) + 1)];
        var at = 0;

        for (var y = 0; y < height; y++)
        {
            raw[at++] = 0;

            for (var x = 0; x < width; x++)
            {
                var red = x < width / 2;
                raw[at++] = 255;
                raw[at++] = red ? (byte)0 : (byte)255;
                raw[at++] = red ? (byte)0 : (byte)255;
            }
        }

        using var compressed = new MemoryStream();

        using (var zlib = new ZLibStream(compressed, CompressionLevel.SmallestSize, leaveOpen: true))
        {
            zlib.Write(raw);
        }

        var header = new byte[13];
        BinaryPrimitives.WriteInt32BigEndian(header, width);
        BinaryPrimitives.WriteInt32BigEndian(header.AsSpan(4), height);
        header[8] = 8;
        header[9] = 2;

        using var png = new MemoryStream();
        png.Write([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]);
        PngChunk(png, "IHDR"u8, header);
        PngChunk(png, "IDAT"u8, compressed.ToArray());
        PngChunk(png, "IEND"u8, []);
        return png.ToArray();
    }

    private static void PngChunk(Stream png, ReadOnlySpan<byte> type, ReadOnlySpan<byte> data)
    {
        Span<byte> number = stackalloc byte[4];
        BinaryPrimitives.WriteInt32BigEndian(number, data.Length);
        png.Write(number);
        png.Write(type);
        png.Write(data);
        BinaryPrimitives.WriteUInt32BigEndian(number, Crc(Crc(0xFFFFFFFF, type), data) ^ 0xFFFFFFFF);
        png.Write(number);
    }

    private static uint Crc(uint start, ReadOnlySpan<byte> bytes)
    {
        var crc = start;

        foreach (var value in bytes)
        {
            crc ^= value;

            for (var bit = 0; bit < 8; bit++)
            {
                crc = (crc & 1) != 0 ? 0xEDB88320 ^ (crc >> 1) : crc >> 1;
            }
        }

        return crc;
    }

    private static string Variable(SystemOneKind kind, string part) => $"DROVER_TEST_DECISION_{kind.Kind.ToUpperInvariant()}_{part}";

    private static string Read(SystemOneKind kind, string part) =>
        Environment.GetEnvironmentVariable(Variable(kind, part))
        ?? throw new InvalidOperationException($"Set {Variable(kind, part)} to run the live test of {kind.DisplayName}.");

    #endregion
}
