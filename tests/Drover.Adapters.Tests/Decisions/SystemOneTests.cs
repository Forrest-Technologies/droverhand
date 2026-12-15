namespace Drover.Adapters.Tests.Decisions;

/// <summary>A decision model kind wired to its fixtures, or to a handler that refuses a private address.</summary>
public static class SystemOneRig
{
    #region Private Fields

    /// <summary>A small bound, so a fixture can be larger than it without being large.</summary>
    public const int TestAnswerBytes = 4096;

    #endregion

    #region Public Methods

    public static (DecisionProviderUnderTest Subject, RecordedHandler? Handler) Start(SystemOneKind kind, string scenario)
    {
        var key = TestKeys.Generate();

        if (scenario == DecisionScenarios.PrivateAddress)
        {
            var refusing = new SystemOneProvider(kind, new FixtureHttpClientFactory(new RefusingHandler()), TestAnswerBytes);
            return (new DecisionProviderUnderTest(refusing, Endpoint(kind), key, Model(kind), () => []) { MaxQuestionsPerRequest = kind.MaxQuestionsPerRequest }, null);
        }

        var handler = new RecordedHandler(RecordedFixture.Load(Path.Combine("systemone", kind.Kind), scenario));
        var provider = new SystemOneProvider(kind, new FixtureHttpClientFactory(handler), TestAnswerBytes * (scenario == DecisionScenarios.Split ? 4 : 1));
        var subject = new DecisionProviderUnderTest(provider, Endpoint(kind), key, Model(kind), handler.Wire) { MaxQuestionsPerRequest = kind.MaxQuestionsPerRequest };
        return (subject, handler);
    }

    /// <summary>The address a connection of the kind has. A fixed-address kind is given one that it must not use.</summary>
    public static ModelEndpoint Endpoint(SystemOneKind kind) => new(
        kind.Kind,
        kind.Kind switch
        {
            "cloudflare_workers_ai" => new Uri("https://api.cloudflare.com/client/v4/accounts/test-account"),
            "microsoft_foundry" => new Uri("https://test-resource.services.ai.azure.com"),
            "systemone_compatible" => new Uri("https://judge.example.test/api/systemone"),
            _ => new Uri("https://wrong.example.test/"),
        });

    public static string Model(SystemOneKind kind) => kind.Kind switch
    {
        "typesafe" => "jev-latest",
        "cloudflare_workers_ai" => "clef-flash",
        "openrouter" => "typesafe/jev-1.14",
        "microsoft_foundry" => "my-decision-deployment",
        _ => "local-judge",
    };

    #endregion

    #region Nested Types

    private sealed class RefusingHandler : HttpMessageHandler
    {
        #region Interface Implementations

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken) =>
            throw new OutboundBlockedException(DecisionScenarios.PrivateAddressRefusal);

        #endregion
    }

    #endregion
}

public sealed class TypeSafeDecisionConformanceTests : DecisionModelConformance
{
    protected override DecisionProviderUnderTest Start(string scenario) => SystemOneRig.Start(SystemOneKinds.TypeSafe, scenario).Subject;
}

public sealed class CloudflareDecisionConformanceTests : DecisionModelConformance
{
    protected override DecisionProviderUnderTest Start(string scenario) => SystemOneRig.Start(SystemOneKinds.CloudflareWorkersAi, scenario).Subject;
}

public sealed class OpenRouterDecisionConformanceTests : DecisionModelConformance
{
    protected override DecisionProviderUnderTest Start(string scenario) => SystemOneRig.Start(SystemOneKinds.OpenRouter, scenario).Subject;
}

public sealed class FoundryDecisionConformanceTests : DecisionModelConformance
{
    protected override DecisionProviderUnderTest Start(string scenario) => SystemOneRig.Start(SystemOneKinds.MicrosoftFoundry, scenario).Subject;
}

public sealed class CompatibleDecisionConformanceTests : DecisionModelConformance
{
    protected override DecisionProviderUnderTest Start(string scenario) => SystemOneRig.Start(SystemOneKinds.Compatible, scenario).Subject;
}

/// <summary>
/// What is particular to this adapter: each kind's address, header and envelope on the wire, a long list of questions
/// split and joined, pictures on each kind's picture wire, box answers read or dropped, and a key that never reaches a
/// message. The fixtures are hand-written from each provider's reference, read 2026-11-26, and for pictures
/// 2026-12-15, except <c>typesafe/locate.json</c>, whose values come from a real answer on 2026-12-15.
/// </summary>
public sealed class SystemOneTests
{
    #region Private Fields

    // A picture's bytes. Nothing here decodes them, so they need only start like their format.
    private static readonly byte[] png = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 9, 8, 7];

    private static readonly byte[] jpeg = [0xFF, 0xD8, 0xFF, 0xE0, 4, 5, 6];

    #endregion

    #region Constants

    private const string TypeSafeImagesHeader = "TypeSafe-Danger-Zone-Images";

    #endregion

    #region Wire

    public static TheoryData<string, string, string, string?> Documented => new()
    {
        { "typesafe", "https://api.typesafe.ai/v1/systemone", "Authorization", "Bearer " },
        { "cloudflare_workers_ai", "https://api.cloudflare.com/client/v4/accounts/test-account/ai/run/@cf/cloudflare/clef-flash", "Authorization", "Bearer " },
        { "openrouter", "https://openrouter.ai/api/alpha/decisions", "Authorization", "Bearer " },
        { "microsoft_foundry", "https://test-resource.services.ai.azure.com/providers/microsoft/v1/systemone", "api-key", null },
        { "systemone_compatible", "https://judge.example.test/api/systemone", "Authorization", "Bearer " },
    };

    [Theory]
    [MemberData(nameof(Documented))]
    public async Task The_request_is_the_documented_shape_for_each_kind(string kindName, string address, string header, string? prefix)
    {
        var kind = SystemOneKinds.All.Single(candidate => candidate.Kind == kindName);
        var (subject, handler) = SystemOneRig.Start(kind, DecisionScenarios.PickOne);
        var question = new DecisionQuestion("risk", "How risky is the action?") { Choices = ["low", "high"] };

        await subject.CreateClient().Decide(new(new Dictionary<string, string> { ["action"] = "Pay the invoice." }, [question]), CancellationToken.None);

        var sent = handler!.Requests.Should().ContainSingle().Subject;
        sent.Method.Should().Be(HttpMethod.Post);
        sent.Uri.Should().Be(new Uri(address));
        sent.Headers[header].Should().Be($"{prefix}{subject.ApiKey}");
        var body = sent.Json;
        body.GetProperty("model").GetString().Should().Be(subject.Model);
        body.GetProperty("state").GetProperty("action").GetString().Should().Be("Pay the invoice.");
        var asked = body.GetProperty("questions").GetProperty("q1");
        asked.GetProperty("type").GetString().Should().Be("choice");
        asked.GetProperty("instructions").GetString().Should().Be("How risky is the action?");
        asked.GetProperty("criteria").EnumerateObject().Select(choice => choice.Name).Should().Equal("low", "high");
        body.EnumerateObject().Select(property => property.Name).Should().BeEquivalentTo(["model", "state", "questions"]);
    }

    [Fact]
    public void Each_kind_says_what_a_connection_gives_and_where_its_calls_go()
    {
        var providers = SystemOneKinds.All.ToDictionary(kind => kind.Kind, kind => (IDecisionModelProvider)new SystemOneProvider(kind, new FixtureHttpClientFactory(new RecordedHandler(RecordedFixture.Load(Path.Combine("systemone", kind.Kind), DecisionScenarios.YesOrNo)))));

        providers.Values.Select(provider => (provider.Kind, provider.AddressRule, provider.KeyRule)).Should().Equal(
            ("typesafe", DecisionAddressRule.Fixed, ModelKeyRule.Required),
            ("cloudflare_workers_ai", DecisionAddressRule.Account, ModelKeyRule.Required),
            ("openrouter", DecisionAddressRule.Fixed, ModelKeyRule.Required),
            ("microsoft_foundry", DecisionAddressRule.Address, ModelKeyRule.Required),
            ("systemone_compatible", DecisionAddressRule.Address, ModelKeyRule.Optional));
        providers["typesafe"].AddressFor("https://ignored.example.test/", null).Should().Be(new Uri("https://api.typesafe.ai/"));
        providers["cloudflare_workers_ai"].AddressFor(null, " abc123 ").Should().Be(new Uri("https://api.cloudflare.com/client/v4/accounts/abc123/"));
        providers["cloudflare_workers_ai"].AddressFor(null, null).Should().BeNull();
        providers["microsoft_foundry"].AddressFor("https://res.services.ai.azure.com", null).Should().Be(new Uri("https://res.services.ai.azure.com"));
        providers["systemone_compatible"].AddressFor("ftp://judge.example.test/", null).Should().BeNull("only http and https are addresses");
        providers.Values.Should().OnlyContain(provider => provider.DisplayName.Length > 0);
        providers.Values.Select(provider => (provider.Kind, provider.ReadsPictures, provider.LocatesInPictures)).Should().Equal(
            ("typesafe", true, true),
            ("cloudflare_workers_ai", true, false),
            ("openrouter", false, false),
            ("microsoft_foundry", false, false),
            ("systemone_compatible", true, false));
    }

    [Fact]
    public async Task A_local_server_with_no_key_is_sent_no_key()
    {
        var (subject, handler) = SystemOneRig.Start(SystemOneKinds.Compatible, DecisionScenarios.YesOrNo);

        await subject.Provider.CreateClient(subject.Endpoint, null, subject.Model)
            .Decide(new(new Dictionary<string, string> { ["action"] = "Look." }, [new("look", "Is it a look?")]), CancellationToken.None);

        handler!.Requests.Single().Headers.Should().NotContainKey("Authorization");
    }

    [Fact]
    public async Task A_long_question_list_is_split_and_joined()
    {
        var (subject, handler) = SystemOneRig.Start(SystemOneKinds.TypeSafe, DecisionScenarios.Split);
        DecisionQuestion[] questions = [.. Enumerable.Range(1, 70).Select(index => new DecisionQuestion($"question_{index}", $"Question {index}?"))];

        var answer = await subject.CreateClient().Decide(new(new Dictionary<string, string> { ["action"] = "Act." }, questions), CancellationToken.None);

        handler!.Requests.Should().HaveCount(2);
        handler.Requests[0].Json.GetProperty("questions").EnumerateObject().Should().HaveCount(SystemOneKinds.MaxQuestionsPerRequest);
        handler.Requests[1].Json.GetProperty("questions").EnumerateObject().Select(question => question.Name)
            .Should().Equal([.. Enumerable.Range(65, 6).Select(index => $"q{index}")]);
        handler.Requests.Should().OnlyContain(request => request.Json.GetProperty("state").GetProperty("action").GetString() == "Act.", "every request carries the whole state");
        answer.Answers.Keys.Should().BeEquivalentTo(questions.Select(question => question.Name));
        answer.InputTokens.Should().Be(1000, "the tokens of both requests are added");
    }

    [Fact]
    public async Task A_question_the_provider_did_not_answer_has_no_answer()
    {
        var (subject, _) = SystemOneRig.Start(SystemOneKinds.OpenRouter, DecisionScenarios.YesOrNo);

        var answer = await subject.CreateClient().Decide(
            new(new Dictionary<string, string> { ["action"] = "Act." }, [new("asked", "Asked?"), new("unanswered", "Unanswered?")]),
            CancellationToken.None);

        answer.Answers.Keys.Should().Equal("asked");
    }

    #endregion

    #region Pictures

    [Fact]
    public async Task A_request_with_no_pictures_is_the_same_bytes_as_before_pictures_on_every_kind()
    {
        foreach (var kind in SystemOneKinds.All)
        {
            var (subject, handler) = SystemOneRig.Start(kind, DecisionScenarios.YesOrNo);

            await subject.CreateClient().Decide(new(new Dictionary<string, string> { ["action"] = "Act." }, [new("act", "Act?")]), CancellationToken.None);

            var sent = handler!.Requests.Should().ContainSingle().Subject;
            sent.Body.Should().Be($$$$"""{"model":"{{{{subject.Model}}}}","state":{"action":"Act."},"questions":{"q1":{"type":"noul","instructions":"Act?"}}}""");
            sent.Headers.Should().NotContainKey(TypeSafeImagesHeader, kind.Kind);
        }
    }

    [Fact]
    public async Task On_the_assets_wire_a_picture_goes_under_a_fresh_reference_the_state_holds_behind_the_images_header()
    {
        var (subject, handler) = SystemOneRig.Start(SystemOneKinds.TypeSafe, DecisionScenarios.Locate);
        var request = Located() with
        {
            Pictures = new Dictionary<string, DecisionPicture> { ["screen"] = new(png, "image/png"), ["photo"] = new(jpeg, "image/jpeg") },
        };

        await subject.CreateClient().Decide(request, CancellationToken.None);

        var sent = handler!.Requests.Should().ContainSingle().Subject;
        sent.Headers[TypeSafeImagesHeader].Should().Be("true");
        var body = sent.Json;
        body.EnumerateObject().Select(property => property.Name).Should().Equal("model", "state", "questions", "assets");
        var assets = body.GetProperty("assets");
        assets.EnumerateObject().Should().HaveCount(2, "every picture is an asset, and every asset is referenced");
        AssetOf(body, "screen").Should().Be($$"""{"type":"image","format":"png","data_base64":"{{Convert.ToBase64String(png)}}"}""");
        AssetOf(body, "photo").Should().Be($$"""{"type":"image","format":"jpg","data_base64":"{{Convert.ToBase64String(jpeg)}}"}""");
        body.GetProperty("state").GetProperty("screen").GetString().Should().MatchRegex("^drv-[0-9a-f]{32}$");
        body.GetProperty("state").GetProperty("action").GetString().Should().Be("Act.");
        var box = body.GetProperty("questions").GetProperty("q2");
        box.EnumerateObject().Select(property => property.Name).Should().Equal("type", "instructions");
        box.GetProperty("type").GetString().Should().Be("box");
        box.GetProperty("instructions").GetString().Should().Be("the Save button in `screen`");
        body.GetProperty("questions").GetProperty("q1").GetProperty("type").GetString().Should().Be("noul");
    }

    [Fact]
    public async Task A_picture_s_reference_is_new_for_every_request_and_every_split_request_carries_the_pictures()
    {
        var (subject, handler) = SystemOneRig.Start(SystemOneKinds.TypeSafe, DecisionScenarios.Split);
        DecisionQuestion[] questions = [.. Enumerable.Range(1, 70).Select(index => new DecisionQuestion($"question_{index}", $"Question {index} about `screen`?"))];
        var request = new DecisionRequest(new Dictionary<string, string> { ["action"] = "Act." }, questions)
        {
            Pictures = new Dictionary<string, DecisionPicture> { ["screen"] = new(png, "image/png") },
        };

        await subject.CreateClient().Decide(request, CancellationToken.None);

        handler!.Requests.Should().HaveCount(2);
        handler.Requests.Should().OnlyContain(sent => sent.Headers[TypeSafeImagesHeader] == "true");
        handler.Requests.Select(sent => AssetOf(sent.Json, "screen")).Should().OnlyContain(asset => asset != null && asset.Contains(Convert.ToBase64String(png)));
        handler.Requests.Select(sent => sent.Json.GetProperty("state").GetProperty("screen").GetString()).Should().OnlyHaveUniqueItems();
    }

    [Fact]
    public async Task On_the_images_wire_pictures_go_in_name_order_and_the_state_says_which_is_which_with_no_extra_header()
    {
        foreach (var kind in new[] { SystemOneKinds.CloudflareWorkersAi, SystemOneKinds.Compatible })
        {
            var (subject, handler) = SystemOneRig.Start(kind, DecisionScenarios.Picture);
            var request = new DecisionRequest(new Dictionary<string, string> { ["action"] = "Act.", ["b_screen"] = "replaced" }, [new("same", "Do `a_screen` and `b_screen` show the same window?")])
            {
                Pictures = new Dictionary<string, DecisionPicture> { ["b_screen"] = new(jpeg, "image/jpeg"), ["a_screen"] = new(png, "image/png") },
            };

            var answer = await subject.CreateClient().Decide(request, CancellationToken.None);

            answer.Answers["same"].Yes.Should().Be(0.93);
            var sent = handler!.Requests.Should().ContainSingle().Subject;
            sent.Headers.Should().NotContainKey(TypeSafeImagesHeader);
            var body = sent.Json;
            body.EnumerateObject().Select(property => property.Name).Should().Equal("model", "images", "state", "questions");
            body.GetProperty("images").EnumerateArray().Select(image => image.GetString()).Should().Equal(Convert.ToBase64String(png), Convert.ToBase64String(jpeg));
            body.GetProperty("state").GetProperty("a_screen").GetString().Should().Be("picture 1");
            body.GetProperty("state").GetProperty("b_screen").GetString().Should().Be("picture 2", "a picture replaces text of the same name");
        }
    }

    [Fact]
    public async Task A_box_answer_is_read_with_its_edges_and_confidence()
    {
        var (subject, _) = SystemOneRig.Start(SystemOneKinds.TypeSafe, DecisionScenarios.Locate);

        var answer = await subject.CreateClient().Decide(Located(), CancellationToken.None);

        answer.Answers["visible"].Yes.Should().Be(0.99);
        answer.Answers["target"].Box.Should().Be(new DecisionBox(0.63, 0.69, 0.94, 0.87, 0.28));
        answer.Answers["done"].Yes.Should().Be(0.01);
        answer.Answers["quit"].Box.Should().Be(new DecisionBox(0.09, 0.69, 0.38, 0.87, 0.89));
        answer.InputTokens.Should().Be(828);
    }

    [Fact]
    public async Task A_box_with_an_edge_out_of_range_or_out_of_order_has_no_answer_and_a_confidence_out_of_range_is_none()
    {
        var (subject, _) = SystemOneRig.Start(SystemOneKinds.TypeSafe, "box_edges");
        DecisionQuestion[] questions = [.. Enumerable.Range(1, 7).Select(index => new DecisionQuestion($"box_{index}", "the Save button in `screen`") { Locate = true })];

        var answer = await subject.CreateClient().Decide(
            new(new Dictionary<string, string>(), questions) { Pictures = new Dictionary<string, DecisionPicture> { ["screen"] = new(png, "image/png") } },
            CancellationToken.None);

        answer.Answers.Keys.Should().BeEquivalentTo(["box_1", "box_5"]);
        answer.Answers["box_1"].Box.Should().Be(new DecisionBox(0.2, 0.1, 0.6, 0.4, null), "a null confidence is kept as none");
        answer.Answers["box_5"].Box!.Confidence.Should().BeNull("a confidence above 1 is no confidence");
    }

    [Theory]
    [InlineData("openrouter")]
    [InlineData("microsoft_foundry")]
    public async Task A_kind_with_no_picture_wire_refuses_a_picture_in_words_before_sending(string kindName)
    {
        var kind = SystemOneKinds.All.Single(candidate => candidate.Kind == kindName);
        var (subject, handler) = SystemOneRig.Start(kind, DecisionScenarios.YesOrNo);

        var asking = () => subject.CreateClient().Decide(
            new(new Dictionary<string, string>(), [new("button", "Is there a button in `screen`?")]) { Pictures = new Dictionary<string, DecisionPicture> { ["screen"] = new(png, "image/png") } },
            CancellationToken.None);

        (await asking.Should().ThrowAsync<ModelProviderException>()).Which.Message.Should().Be(
            $"{kind.DisplayName} is not sent pictures, so a question about a picture cannot go to it. Choose a decision model that reads pictures.");
        handler!.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_kind_that_reads_but_does_not_locate_refuses_a_locate_question_in_words_before_sending()
    {
        var (subject, handler) = SystemOneRig.Start(SystemOneKinds.CloudflareWorkersAi, DecisionScenarios.Picture);

        var asking = () => subject.CreateClient().Decide(Located(), CancellationToken.None);

        (await asking.Should().ThrowAsync<ModelProviderException>()).Which.Message.Should().Be(
            "Cloudflare Workers AI does not say where something is in a picture. Choose a decision model that locates in pictures.");
        handler!.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task Each_picture_bound_is_refused_in_its_own_words_and_none_says_the_picture()
    {
        var (subject, handler) = SystemOneRig.Start(SystemOneKinds.TypeSafe, DecisionScenarios.Picture);
        var big = new byte[SystemOneKinds.MaxPictureBytes + 1];
        big.AsSpan().Fill(0x41);
        (Dictionary<string, DecisionPicture> Pictures, string Says)[] cases =
        [
            (Enumerable.Range(1, SystemOneKinds.MaxPictures + 1).ToDictionary(index => $"s{index}", _ => new DecisionPicture(png, "image/png")), "at most 4 pictures"),
            (new() { ["s"] = new(png, "image/webp") }, "a PNG or a JPEG"),
            (new() { ["s"] = new([], "image/png") }, "at least one byte"),
            (new() { ["s"] = new(big, "image/png") }, "at most 4 MiB"),
            (Enumerable.Range(1, 3).ToDictionary(index => $"s{index}", _ => new DecisionPicture(new byte[3 * 1024 * 1024], "image/png")), "at most 8 MiB together"),
        ];

        foreach (var (pictures, says) in cases)
        {
            var asking = () => subject.CreateClient().Decide(new(new Dictionary<string, string>(), [new("q", "Is it?")]) { Pictures = pictures }, CancellationToken.None);

            var failure = (await asking.Should().ThrowAsync<ModelProviderException>()).Which;
            failure.Message.Should().Contain(says);
            failure.ToString().Should().NotContain("QUFBQUFB").And.NotContain(Convert.ToBase64String(png));
        }

        handler!.Requests.Should().BeEmpty();
    }

    #endregion

    #region Keys

    [Fact]
    public async Task A_key_is_never_logged()
    {
        List<string> said = [];

        foreach (var kind in SystemOneKinds.All)
        {
            foreach (var scenario in new[] { DecisionScenarios.InvalidKey, DecisionScenarios.RateLimited, DecisionScenarios.NotThisApi, DecisionScenarios.TooLarge, DecisionScenarios.PrivateAddress })
            {
                var (subject, _) = SystemOneRig.Start(kind, scenario);

                said.Add(await FailureOf(subject));
                var tested = await subject.Provider.TestConnection(subject.Endpoint, subject.ApiKey, subject.Model, CancellationToken.None);
                said.Add(tested.Message);
                said.Should().OnlyContain(text => !text.Contains(subject.ApiKey!, StringComparison.Ordinal), $"{kind.Kind} {scenario} must not say the key");
            }
        }

        said.Should().NotBeEmpty();
    }

    [Fact]
    public async Task A_kind_that_needs_a_key_is_not_tested_without_one()
    {
        var (subject, handler) = SystemOneRig.Start(SystemOneKinds.TypeSafe, DecisionScenarios.TestConnection);

        var result = await subject.Provider.TestConnection(subject.Endpoint, null, subject.Model, CancellationToken.None);

        result.Failure.Should().Be(ModelFailure.InvalidKey);
        handler!.Requests.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    // The questions of the recorded locate answer, in its order, over one picture.
    private static DecisionRequest Located() =>
        new(new Dictionary<string, string> { ["action"] = "Act." },
        [
            new("visible", "Is a dialog showing in `screen`?"),
            new("target", "the Save button in `screen`") { Locate = true },
            new("done", "Has the file been saved, as `screen` shows?"),
            new("quit", "the Quit button in `screen`") { Locate = true },
        ])
        {
            Pictures = new Dictionary<string, DecisionPicture> { ["screen"] = new(png, "image/png") },
        };

    // The asset the state names under a picture's name, as its raw JSON, or null.
    private static string? AssetOf(JsonElement body, string name) =>
        body.GetProperty("state").TryGetProperty(name, out var reference)
        && body.GetProperty("assets").TryGetProperty(reference.GetString()!, out var asset)
            ? asset.GetRawText()
            : null;

    // Everything a failure says about itself, its message and its stack included.
    private static async Task<string> FailureOf(DecisionProviderUnderTest subject)
    {
        try
        {
            await subject.CreateClient().Decide(new(new Dictionary<string, string> { ["action"] = "Act." }, [new("act", "Act?")]), CancellationToken.None);
            return string.Empty;
        }
        catch (ModelProviderException failure)
        {
            return $"{failure.Message}\n{failure}";
        }
    }

    #endregion
}
