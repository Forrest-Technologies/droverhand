namespace Drover.Adapters.Tests;

public sealed class CopilotProtocolTests
{
    #region Selection

    [Theory]
    [InlineData("gpt-4.1", "ChatCompletions")]
    [InlineData("gpt-4o-mini", "ChatCompletions")]
    [InlineData("gpt-5-mini", "Responses")]
    [InlineData("o3", "Responses")]
    [InlineData("o4-mini", "Responses")]
    [InlineData("codex-mini-latest", "Responses")]
    [InlineData("claude-sonnet-4.5", "AnthropicMessages")]
    public void Model_families_are_routed_to_their_wire_protocol(string model, string expected) =>
        CopilotProtocol.Select(model).ToString().Should().Be(expected);

    [Fact]
    public async Task Each_protocol_uses_its_request_path_and_copilot_headers()
    {
        foreach (var scenario in new[]
        {
            new Scenario("gpt-4.1", "/chat/completions", ScriptedHandler.ChatReply),
            new Scenario("gpt-5", "/responses", ResponsesReply),
            new Scenario("claude-sonnet-4", "/v1/messages", AnthropicReply),
        })
        {
            SentRequest? sent = null;
            var handler = new ScriptedHandler(async (request, _, cancellation) =>
            {
                sent = new SentRequest(
                    request.Method,
                    request.RequestUri!,
                    request.Headers.ToDictionary(
                        header => header.Key,
                        header => string.Join(',', header.Value),
                        StringComparer.OrdinalIgnoreCase),
                    request.Content is null ? string.Empty : await request.Content.ReadAsStringAsync(cancellation));
                return ScriptedHandler.Json(HttpStatusCode.OK, scenario.Reply);
            });
            var provider = new CopilotPlanProvider(
                new FixtureHttpClientFactory(handler),
                new SettableOptions<CopilotPlanOptions>(new CopilotPlanOptions()));
            using var client = provider.CreateChatClient(
                new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!),
                "copilot-token",
                scenario.Model,
                new ModelSettings { MaxOutputTokens = 256 });

            await client.GetResponse(
                new ModelChatRequest(
                    [new ModelChatMessage("user", [new ModelText("Reply briefly.")])],
                    new ModelChatOptions()),
                TestContext.Current.CancellationToken);

            sent.Should().NotBeNull();
            sent!.Uri.AbsolutePath.Should().Be(scenario.Path);
            sent.Headers["Authorization"].Should().Be("Bearer copilot-token");
            sent.Headers["Copilot-Integration-Id"].Should().Be("vscode-chat");
            sent.Headers["X-Initiator"].Should().Be("user");
        }
    }

    #endregion

    #region Fixtures

    private const string ResponsesReply =
        """
        {"id":"resp_1","object":"response","created_at":1,"status":"completed","error":null,"incomplete_details":null,"model":"gpt-5","output":[{"type":"message","id":"msg_1","status":"completed","role":"assistant","content":[{"type":"output_text","text":"Ready.","annotations":[]}]}],"parallel_tool_calls":true,"store":false,"usage":{"input_tokens":2,"input_tokens_details":{"cached_tokens":0},"output_tokens":1,"output_tokens_details":{"reasoning_tokens":0},"total_tokens":3}}
        """;

    private const string AnthropicReply =
        """
        {"id":"msg_1","type":"message","role":"assistant","model":"claude-sonnet-4","content":[{"type":"text","text":"Ready."}],"stop_reason":"end_turn","stop_sequence":null,"usage":{"input_tokens":2,"output_tokens":1,"cache_creation_input_tokens":0,"cache_read_input_tokens":0}}
        """;

    private sealed record Scenario(string Model, string Path, string Reply);

    #endregion
}

public sealed class CopilotResponsesConformanceTests : ModelProviderConformance
{
    #region Public Methods

    protected override ConformanceClaims Claims => new(
        StructuredOutput: true,
        ReasoningText: true,
        ProtectedReasoning: true,
        CachedUsage: true);

    protected override ProviderUnderTest Start(string scenario) =>
        ProtocolRig.Start("openai-responses", "gpt-5-test", ResponsesWire.Instance, scenario);

    #endregion
}

public sealed class CopilotAnthropicConformanceTests : ModelProviderConformance
{
    #region Public Methods

    protected override ConformanceClaims Claims => new(
        StructuredOutput: true,
        ReasoningText: true,
        ProtectedReasoning: true,
        CachedUsage: true,
        JsonObject: false,
        PdfInput: true);

    protected override ProviderUnderTest Start(string scenario) =>
        ProtocolRig.Start("anthropic", "claude-test-model", AnthropicWire.Instance, scenario, skipModelFactRead: true);

    #endregion
}

internal static class ProtocolRig
{
    #region Public Methods

    public static ProviderUnderTest Start(
        string folder,
        string model,
        IChatWire wire,
        string scenario,
        bool skipModelFactRead = false)
    {
        var isCatalogScenario = scenario is ConformanceScenarios.ListModels or ConformanceScenarios.TestConnection;
        if (isCatalogScenario)
        {
            var catalog = folder == "anthropic"
                ? Catalog(model, pdf: true)
                : Catalog(model, pdf: false);
            var catalogHandler = new ScriptedHandler((_, _, _) =>
                Task.FromResult(ScriptedHandler.Json(HttpStatusCode.OK, catalog)));
            var catalogProvider = new CopilotPlanProvider(
                new FixtureHttpClientFactory(catalogHandler),
                new SettableOptions<CopilotPlanOptions>(new CopilotPlanOptions()));
            return new ProviderUnderTest(
                catalogProvider,
                new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, catalogProvider.FixedAddress!),
                TestKeys.Generate(),
                model,
                () => []);
        }

        var fixture = RecordedFixture.Load(folder, scenario);
        var exchanges = fixture.Exchanges;
        if (skipModelFactRead)
        {
            exchanges =
            [
                .. exchanges.Where(exchange =>
                    exchange.Method != "GET" || !exchange.Path.EndsWith($"/{model}", StringComparison.Ordinal)),
            ];
        }
        var handler = new RecordedHandler(new RecordedFixture
        {
            Provenance = fixture.Provenance,
            Note = fixture.Note,
            Exchanges = exchanges,
            Streams = fixture.Streams,
        });
        var provider = new CopilotPlanProvider(
            new FixtureHttpClientFactory(handler),
            new SettableOptions<CopilotPlanOptions>(new CopilotPlanOptions()));
        var connection = new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!);
        var subject = new ProviderUnderTest(
            provider,
            connection,
            TestKeys.Generate(),
            model,
            handler.Wire)
        {
            Wire = wire,
        };
        return subject;
    }

    private static string Catalog(string model, bool pdf) => new JsonObject
    {
        ["data"] = new JsonArray(new JsonObject
        {
            ["id"] = model,
            ["model_picker_enabled"] = true,
            ["policy"] = new JsonObject { ["state"] = "enabled" },
            ["capabilities"] = new JsonObject
            {
                ["supports"] = new JsonObject
                {
                    ["tool_calls"] = true,
                    ["vision"] = true,
                    ["reasoning"] = true,
                    ["structured_outputs"] = true,
                    ["pdf_input"] = pdf,
                },
                ["limits"] = new JsonObject { ["max_output_tokens"] = 65_536 },
            },
        }),
    }.ToJsonString();

    #endregion
}
