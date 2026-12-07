namespace Drover.Adapters.Tests;

/// <summary>What the Venice adapter puts on the wire: the model suffix, the key, and the reasoning setting.</summary>
public sealed class VeniceRequestTests
{
    #region System Prompt

    [Fact]
    public async Task Switches_off_the_providers_system_prompt_on_every_chat_request_including_a_tool_follow_up()
    {
        var rig = VeniceRig.Start(ConformanceScenarios.ToolCall);
        var client = rig.Subject.CreateChatClient();
        var options = new ChatOptions { Tools = [AIFunctionFactory.Create(() => "Sunny", "get_weather")] };
        List<ChatMessage> conversation = [new(ChatRole.User, ModelProviderConformance.WeatherPrompt)];

        var first = await client.Ask(conversation, options);
        var call = first.Messages.SelectMany(message => message.Contents).OfType<FunctionCallContent>().Single();
        conversation.AddRange(first.Messages);
        conversation.Add(new ChatMessage(ChatRole.Tool, [new FunctionResultContent(call.CallId, "Sunny")]));
        await client.Ask(conversation, options);

        var chatRequests = rig.Handler.Requests.Where(IsChat).ToList();
        chatRequests.Should().HaveCount(2, "the follow-up that carries the tool result is a request too");
        chatRequests.Should().OnlyContain(request =>
            request.Json.GetProperty("model").GetString() == "kimi-k3:include_venice_system_prompt=false");
    }

    [Fact]
    public async Task Switches_off_the_providers_system_prompt_when_streaming()
    {
        var rig = VeniceRig.Start(ConformanceScenarios.Streaming);

        await foreach (var update in rig.Subject.CreateChatClient().Stream("Say hello."))
        {
            update.Contents.Should().NotBeNull();
        }

        rig.Handler.Requests.Single(IsChat).Json.GetProperty("model").GetString()
            .Should().Be("kimi-k3:include_venice_system_prompt=false");
    }

    [Fact]
    public async Task Prepends_nothing_to_the_bots_own_instructions()
    {
        var rig = VeniceRig.Start(ConformanceScenarios.PlainReply);
        List<ChatMessage> conversation =
        [
            new(ChatRole.System, "You are a careful assistant."),
            new(ChatRole.User, "Say hello."),
        ];

        await rig.Subject.CreateChatClient().Ask(conversation);

        var messages = rig.Handler.Requests.Single(IsChat).Json.GetProperty("messages").EnumerateArray().ToList();
        messages.Select(message => message.GetProperty("role").GetString()).Should().Equal("system", "user");
        messages[0].GetProperty("content").GetString().Should().Be("You are a careful assistant.");
    }

    #endregion

    #region Provider Options

    [Theory]
    [InlineData(WebSearchMode.Off, "kimi-k3:include_venice_system_prompt=false")]
    [InlineData(WebSearchMode.On, "kimi-k3:include_venice_system_prompt=false&enable_web_search=on&include_search_results_in_stream=true")]
    [InlineData(WebSearchMode.Automatic, "kimi-k3:include_venice_system_prompt=false&enable_web_search=auto&include_search_results_in_stream=true")]
    public async Task Sends_the_bots_web_search_choice_in_the_model_suffix(WebSearchMode mode, string expectedModel)
    {
        var rig = VeniceRig.Start(ConformanceScenarios.PlainReply);
        var client = rig.Subject.Provider.CreateChatClient(
            rig.Subject.Connection,
            rig.Subject.ApiKey,
            rig.Subject.ModelId,
            new ModelSettings { WebSearch = mode });

        await client.Ask("Say hello.");

        rig.Handler.Requests.Single(IsChat).Json.GetProperty("model").GetString().Should().Be(expectedModel);
    }

    [Fact]
    public async Task Turns_the_neutral_setting_none_into_the_documented_thinking_switch()
    {
        var rig = VeniceRig.Start(ConformanceScenarios.PlainReply);
        var options = new ChatOptions { Reasoning = new ReasoningOptions { Effort = ReasoningEffort.None } };

        await rig.Subject.CreateChatClient().Ask("Say hello.", options);

        var body = rig.Handler.Requests.Single(IsChat).Json;
        body.GetProperty("model").GetString().Should().Be("kimi-k3:include_venice_system_prompt=false&disable_thinking=true");
        body.TryGetProperty("reasoning_effort", out _).Should().BeFalse();
    }

    [Theory]
    [InlineData(ReasoningEffort.Low, "low")]
    [InlineData(ReasoningEffort.Medium, "medium")]
    [InlineData(ReasoningEffort.High, "high")]
    [InlineData(ReasoningEffort.ExtraHigh, "xhigh")]
    public async Task Maps_the_neutral_effort_to_the_providers_effort_field(ReasoningEffort effort, string expected)
    {
        var rig = VeniceRig.Start(ConformanceScenarios.PlainReply);
        var options = new ChatOptions { Reasoning = new ReasoningOptions { Effort = effort } };

        await rig.Subject.CreateChatClient().Ask("Say hello.", options);

        var body = rig.Handler.Requests.Single(IsChat).Json;
        body.GetProperty("reasoning_effort").GetString().Should().Be(expected);
        body.GetProperty("model").GetString().Should().NotContain("disable_thinking");
    }

    [Theory]
    [InlineData("max", false)]
    [InlineData("max", true)]
    [InlineData("minimal", false)]
    [InlineData("minimal", true)]
    public async Task Preserves_provider_efforts_missing_from_the_framework_enum(string effort, bool streaming)
    {
        var rig = VeniceRig.Start(streaming ? ConformanceScenarios.Streaming : ConformanceScenarios.PlainReply);
        using var client = rig.Subject.Provider.CreateChatClient(
            rig.Subject.Connection,
            rig.Subject.ApiKey,
            rig.Subject.ModelId,
            new ModelSettings { ReasoningEffort = effort, Temperature = 0.25, MaxOutputTokens = 64, WebSearch = WebSearchMode.On });
        var options = new ChatOptions
        {
            TopP = 0.9f,
            Tools = [AIFunctionFactory.Create(() => "Sunny", "get_weather")],
            ResponseFormat = ChatResponseFormat.ForJsonSchema(AIJsonUtilities.CreateJsonSchema(typeof(string)), "answer"),
        };

        if (streaming)
        {
            await client.StreamToEnd("Say hello.", options);
        }
        else
        {
            await client.Ask("Say hello.", options);
        }

        var body = rig.Handler.Requests.Single(IsChat).Json;
        body.GetProperty("reasoning_effort").GetString().Should().Be(effort);
        body.GetProperty("model").GetString().Should().Be("kimi-k3:include_venice_system_prompt=false&enable_web_search=on&include_search_results_in_stream=true");
        body.GetProperty("temperature").GetSingle().Should().Be(0.25f);
        body.GetProperty("max_completion_tokens").GetInt32().Should().Be(64);
        body.GetProperty("top_p").GetSingle().Should().Be(0.9f);
        body.GetProperty("tools")[0].GetProperty("function").GetProperty("name").GetString().Should().Be("get_weather");
        body.GetProperty("response_format").GetProperty("json_schema").GetProperty("name").GetString().Should().Be("answer");
    }

    [Theory]
    [InlineData(false, false)]
    [InlineData(false, true)]
    [InlineData(true, false)]
    [InlineData(true, true)]
    public async Task Json_reply_preference_does_not_force_json_when_tools_can_run(bool offerTools, bool streaming)
    {
        var rig = VeniceRig.Start(streaming ? ConformanceScenarios.Streaming : ConformanceScenarios.PlainReply);
        using var client = rig.Subject.Provider.CreateChatClient(
            rig.Subject.Connection,
            rig.Subject.ApiKey,
            rig.Subject.ModelId,
            new ModelSettings { StructuredOutput = true });
        var options = new ChatOptions
        {
            Tools = offerTools ? [AIFunctionFactory.Create(() => "Sunny", "get_weather")] : [],
        };

        if (streaming)
        {
            await client.StreamToEnd("Say hello.", options);
        }
        else
        {
            await client.Ask("Say hello.", options);
        }

        var body = rig.Handler.Requests.Single(IsChat).Json;
        if (offerTools)
        {
            body.GetProperty("tools").GetArrayLength().Should().Be(1);
            body.TryGetProperty("response_format", out _).Should().BeFalse();
        }
        else
        {
            body.GetProperty("response_format").GetProperty("type").GetString().Should().Be("json_object");
        }
    }

    [Fact]
    public async Task Conversation_show_tool_definition_and_schema_are_sent_intact_on_wire_request()
    {
        const string Description = "Renders an inline UI card in the conversation instead of standalone HTML files or sandbox screenshots.";
        var schema = JsonElement.Parse(
            """
            {
              "type": "object",
              "properties": {
                "kind": { "type": "string", "enum": ["replies", "choices", "form", "checklist", "table", "board"] },
                "title": { "type": "string", "minLength": 1, "maxLength": 200 },
                "rows": {
                  "anyOf": [
                    { "type": "array", "items": { "type": "array", "items": { "type": "string" } }, "minItems": 1 },
                    { "type": "array", "items": { "type": "object", "properties": { "label": { "type": "string" }, "value": { "type": "string" } }, "required": ["label"], "additionalProperties": false }, "minItems": 0 }
                  ]
                },
                "figures": {
                  "type": "array",
                  "items": { "type": "object", "properties": { "value": { "type": "string" }, "label": { "type": "string" } }, "required": ["value", "label"], "additionalProperties": false },
                  "minItems": 1
                }
              },
              "required": ["kind", "title"],
              "oneOf": [
                { "properties": { "kind": { "const": "replies" } }, "required": ["replies"] },
                { "properties": { "kind": { "const": "choices" } }, "required": ["choices"] },
                { "properties": { "kind": { "const": "form" } }, "required": ["fields"] },
                { "properties": { "kind": { "const": "checklist" } }, "required": ["items"] },
                { "properties": { "kind": { "const": "table" } }, "required": ["columns", "rows"] },
                { "properties": { "kind": { "const": "board" } }, "required": ["figures"] }
              ],
              "additionalProperties": false
            }
            """);
        var options = new ChatOptions { Tools = [new CardToolDeclaration("conversation_show", Description, schema)] };

        Rig[] rigs =
        [
            VeniceRig.Start(ConformanceScenarios.PlainReply),
            CompatibleRig.Start(ConformanceScenarios.PlainReply),
        ];

        foreach (var rig in rigs)
        {
            await rig.Subject.CreateChatClient().Ask("Show the MSFT stock quote.", options);

            var body = rig.Handler.Requests.Single(IsChat).Json;
            var tool = body.GetProperty("tools").EnumerateArray().Single();
            tool.GetProperty("type").GetString().Should().Be("function");
            var function = tool.GetProperty("function");
            function.GetProperty("name").GetString().Should().Be("conversation_show");
            function.GetProperty("description").GetString().Should().Be(Description);

            var parameters = function.GetProperty("parameters");
            JsonNode.DeepEquals(JsonNode.Parse(parameters.GetRawText()), JsonNode.Parse(schema.GetRawText()))
                .Should().BeTrue("the full card schema including anyOf and oneOf must reach the provider intact");
        }
    }

    #endregion

    #region Keys

    [Fact]
    public async Task Sends_the_key_as_a_bearer_token_on_chat()
    {
        var rig = VeniceRig.Start(ConformanceScenarios.PlainReply);

        await rig.Subject.CreateChatClient().Ask("Say hello.");

        rig.Handler.Requests.Single(IsChat).Headers["Authorization"].Should().Be($"Bearer {rig.Subject.ApiKey}");
    }

    [Fact]
    public async Task Lists_models_without_sending_a_key()
    {
        var rig = VeniceRig.Start(ConformanceScenarios.ListModels);

        await rig.Subject.Provider.ListModels(rig.Subject.Connection, null, TestContext.Current.CancellationToken);

        rig.Handler.Requests.Should().OnlyContain(request => !request.Headers.ContainsKey("Authorization"));
    }

    [Fact]
    public void Refuses_to_build_a_chat_client_without_a_key()
    {
        var rig = VeniceRig.Start(ConformanceScenarios.PlainReply);

        var build = () => rig.Subject.Provider.CreateChatClient(
            rig.Subject.Connection,
            null,
            rig.Subject.ModelId,
            new ModelSettings());

        build.Should().Throw<ModelProviderException>().Which.Failure.Should().Be(ModelFailure.InvalidKey);
    }

    [Fact]
    public async Task Ignores_any_address_on_the_connection_because_the_address_is_fixed()
    {
        var rig = VeniceRig.Start(ConformanceScenarios.PlainReply);
        var elsewhere = new ModelEndpoint(VeniceProvider.ConnectionKind, new Uri("https://elsewhere.example.test/v1"));

        await rig.Subject.Provider
            .CreateChatClient(elsewhere, rig.Subject.ApiKey, rig.Subject.ModelId, new ModelSettings())
            .Ask("Say hello.");

        rig.Handler.Requests.Single().Uri.Host.Should().Be("api.venice.ai");
    }

    #endregion

    #region Adapter Fixtures

    private static bool IsChat(SentRequest request) => request.Uri.AbsolutePath.EndsWith("/chat/completions");

    private sealed class CardToolDeclaration(string name, string description, JsonElement schema) : AIFunctionDeclaration
    {
        public override string Name => name;

        public override string Description => description;

        public override JsonElement JsonSchema => schema;
    }

    #endregion
}
