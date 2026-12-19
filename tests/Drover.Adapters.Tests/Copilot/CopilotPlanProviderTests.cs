namespace Drover.Adapters.Tests;

public sealed class CopilotPlanProviderTests
{
    #region Listing

    [Fact]
    public async Task A_failed_model_list_is_reported_in_plain_words()
    {
        var provider = Provider(_ => Task.FromResult(new HttpResponseMessage(HttpStatusCode.BadGateway)));

        var listing = () => provider.ListModels(
            new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!),
            "session-token",
            TestContext.Current.CancellationToken);

        var failure = await listing.Should().ThrowAsync<ModelProviderException>();
        failure.Which.Failure.Should().Be(ModelFailure.Unreachable);
        failure.Which.Message.Should().Contain("HTTP 502");
    }

    [Fact]
    public async Task An_empty_catalog_is_returned_as_empty()
    {
        var provider = Provider(_ => Task.FromResult(ScriptedHandler.Json(HttpStatusCode.OK, """{"data":[]}""")));

        var models = await provider.ListModels(
            new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!),
            "session-token",
            TestContext.Current.CancellationToken);

        models.Should().BeEmpty();
    }

    [Fact]
    public async Task A_failed_list_fails_the_connection_test_with_the_same_words()
    {
        var provider = Provider(_ => Task.FromResult(new HttpResponseMessage(HttpStatusCode.BadGateway)));

        var result = await provider.TestConnection(
            new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!),
            "session-token",
            TestContext.Current.CancellationToken);

        result.Succeeded.Should().BeFalse();
        result.Failure.Should().Be(ModelFailure.Unreachable);
        result.Message.Should().Contain("HTTP 502");
    }

    [Fact]
    public async Task Model_discovery_uses_the_account_endpoint_without_mutating_policy()
    {
        List<SentRequest> requests = [];
        var provider = Provider(async request =>
        {
            requests.Add(await Capture(request));
            return ScriptedHandler.Json(
                HttpStatusCode.OK,
                """{"data":[{"id":"existing","model_picker_enabled":true,"policy":{"state":"enabled"},"capabilities":{"supports":{"tool_calls":true}}},{"id":"new-model","model_picker_enabled":true,"policy":{"state":"unconfigured"},"capabilities":{"supports":{"tool_calls":true}}}]}""");
        });
        var endpoint = new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!)
        {
            SignInDetails = new Dictionary<string, string>
            {
                [CopilotPlanSignIn.ApiAddressDetail] = "https://api.business.githubcopilot.com/",
            },
        };

        var models = await provider.ListModels(endpoint, "session-token", TestContext.Current.CancellationToken);

        models.Select(model => model.Id).Should().Equal("existing");
        requests.Should().ContainSingle();
        requests.Single().Method.Should().Be(HttpMethod.Get);
        requests.Single().Uri.AbsoluteUri.Should().Be("https://api.business.githubcopilot.com/models");
        requests.Should().OnlyContain(request =>
            request.Headers["Authorization"] == "Bearer session-token"
            && request.Headers["Copilot-Integration-Id"] == "vscode-chat"
            && request.Headers["Editor-Version"].StartsWith("vscode/", StringComparison.Ordinal));
    }

    [Fact]
    public async Task A_connection_test_only_reads_the_model_catalog()
    {
        List<SentRequest> requests = [];
        var provider = Provider(async request =>
        {
            requests.Add(await Capture(request));
            return ScriptedHandler.Json(
                HttpStatusCode.OK,
                """{"data":[{"id":"existing","model_picker_enabled":true,"policy":{"state":"enabled"},"capabilities":{"supports":{"tool_calls":true}}},{"id":"new-model","model_picker_enabled":true,"policy":{"state":"unconfigured"},"capabilities":{"supports":{"tool_calls":true}}}]}""");
        });

        var result = await provider.TestConnection(
            new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!),
            "session-token",
            TestContext.Current.CancellationToken);

        result.Succeeded.Should().BeTrue();
        requests.Should().ContainSingle().Which.Method.Should().Be(HttpMethod.Get);
    }

    [Fact]
    public async Task Chat_requests_name_the_initiator_and_vision_content()
    {
        List<SentRequest> requests = [];
        var provider = Provider(async request =>
        {
            requests.Add(await Capture(request));
            return ScriptedHandler.Json(HttpStatusCode.OK, ScriptedHandler.ChatReply);
        });
        using var client = provider.CreateChatClient(
            new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!),
            "session-token",
            "gpt-4.1",
            new ModelSettings());
        byte[] picture = [1, 2, 3];

        await client.GetResponse(
            new ModelChatRequest(
                [new ModelChatMessage("user", [new ModelText("Look."), new ModelData(picture, "image/png")])],
                new ModelChatOptions()),
            TestContext.Current.CancellationToken);
        await client.GetResponse(
            new ModelChatRequest(
            [
                new ModelChatMessage(
                    "assistant",
                    [new ModelToolCall("call-1", "weather", JsonSerializer.SerializeToElement(new { city = "Paris" }))]),
                new ModelChatMessage(
                    "tool",
                    [new ModelToolResult("call-1", JsonSerializer.SerializeToElement("Sunny"))]),
            ],
            new ModelChatOptions()),
            TestContext.Current.CancellationToken);

        requests.Should().HaveCount(2);
        requests[0].Headers["X-Initiator"].Should().Be("user");
        requests[0].Headers["Copilot-Vision-Request"].Should().Be("true");
        requests[0].Headers["Openai-Intent"].Should().Be("conversation-panel");
        requests[1].Headers["X-Initiator"].Should().Be("agent");
        requests[1].Headers.Should().NotContainKey("Copilot-Vision-Request");
    }

    #endregion

    #region Private Methods

    private static CopilotPlanProvider Provider(Func<HttpRequestMessage, Task<HttpResponseMessage>> respond) =>
        new(
            new FixtureHttpClientFactory(new ScriptedHandler((request, _, _) => respond(request))),
            new SettableOptions<CopilotPlanOptions>(new CopilotPlanOptions()));

    private static async Task<SentRequest> Capture(HttpRequestMessage request) =>
        new(
            request.Method,
            request.RequestUri!,
            request.Headers.ToDictionary(
                header => header.Key,
                header => string.Join(',', header.Value),
                StringComparer.OrdinalIgnoreCase),
            request.Content is null ? string.Empty : await request.Content.ReadAsStringAsync());

    #endregion
}
