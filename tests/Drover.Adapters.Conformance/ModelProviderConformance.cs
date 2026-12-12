namespace Drover.Adapters.Conformance;

/// <summary>
/// The suite every <see cref="IModelClientProvider"/> must pass. An adapter's test class derives from this,
/// says which optional features it claims, and serves canned responses for each scenario.
/// A new behavior every adapter must have is added here first.
/// </summary>
public abstract class ModelProviderConformance
{
    #region Private Fields

    public const string GreetingPrompt = "Say hello.";

    public const string WeatherPrompt = "What is the weather in Paris?";

    public const string StructuredPrompt = "Report the weather in Paris.";

    public const string ReasoningPrompt = "What is 15 percent of 240?";

    public const string PdfPrompt = "What does this document say?";

    /// <summary>A one-page PDF with nothing on it. Its bytes only need to reach the wire unchanged.</summary>
    private const string SamplePdf = "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj 3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 100]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n";

    #endregion

    #region Adapter Hooks

    protected abstract ConformanceClaims Claims { get; }

    protected abstract ProviderUnderTest Start(string scenario);

    #endregion

    #region Model Listing

    [Fact]
    public async Task Lists_the_models_the_connection_offers()
    {
        var subject = Start(ConformanceScenarios.ListModels);

        var models = await subject.Provider.ListModels(subject.Connection, subject.ApiKey, CancellationToken.None);

        models.Should().NotBeEmpty();
        models.Should().OnlyContain(model => model.Id != string.Empty && model.DisplayName != string.Empty);
        models.Select(model => model.Id).Should().OnlyHaveUniqueItems().And.Contain(subject.ModelId);
    }

    [Fact]
    public async Task Claims_optional_features_only_where_the_model_record_says_so()
    {
        var subject = Start(ConformanceScenarios.ListModels);

        var models = await subject.Provider.ListModels(subject.Connection, subject.ApiKey, CancellationToken.None);
        var capabilities = models.Single(model => model.Id == subject.ModelId).Capabilities;

        capabilities.StructuredOutput.Should().Be(Claims.StructuredOutput);
        capabilities.Reasoning.Should().Be(Claims.ReasoningText);
        capabilities.PdfInput.Should().Be(Claims.PdfInput);
    }

    [Fact]
    public async Task Test_connection_succeeds_with_a_working_key()
    {
        var subject = Start(ConformanceScenarios.TestConnection);

        var result = await subject.Provider.TestConnection(subject.Connection, subject.ApiKey, CancellationToken.None);

        result.Succeeded.Should().BeTrue(result.Message);
        result.Failure.Should().BeNull();
        result.Message.Should().NotBeNullOrWhiteSpace();
    }

    #endregion

    #region Chat

    [Fact]
    public async Task Answers_a_plain_message()
    {
        var subject = Start(ConformanceScenarios.PlainReply);

        var response = await subject.CreateChatClient().GetResponse(Prompt(GreetingPrompt));

        Text(response.Messages.SelectMany(message => message.Contents)).Should().NotBeNullOrWhiteSpace();
        VendorTypesIn(response).Should().BeEmpty("no vendor object may leave the adapter");
    }

    [Fact]
    public async Task Streams_a_reply_in_several_parts()
    {
        var subject = Start(ConformanceScenarios.Streaming);

        List<ModelChatUpdate> updates = [];

        await foreach (var update in subject.CreateChatClient().GetStreamingResponse(Prompt(GreetingPrompt)))
        {
            updates.Add(update);
        }

        updates.Count(update => !string.IsNullOrEmpty(Text(update.Contents))).Should().BeGreaterThan(1);
        Text(updates.SelectMany(update => update.Contents)).Should().NotBeNullOrWhiteSpace();
        updates.SelectMany(update => VendorTypesIn(update)).Should().BeEmpty("no vendor object may leave the adapter");
    }

    [Fact]
    public async Task Completes_a_tool_call_round_trip()
    {
        var subject = Start(ConformanceScenarios.ToolCall);
        var client = subject.CreateChatClient();
        var options = new ModelChatOptions { Tools = [new ModelTool("get_weather", "Weather for a city", JsonSerializer.SerializeToElement(new { type = "object", properties = new { city = new { type = "string" } } }))] };
        List<ModelChatMessage> conversation = [new("user", [new ModelText(WeatherPrompt)])];

        var first = await client.GetResponse(new ModelChatRequest(conversation, options));
        var call = first.Messages.SelectMany(message => message.Contents).OfType<ModelToolCall>().Single();

        call.Name.Should().Be("get_weather");
        call.Arguments.TryGetProperty("city", out _).Should().BeTrue();
        call.Arguments.GetProperty("city").GetString().Should().Be("Paris");

        conversation.AddRange(first.Messages);
        conversation.Add(new ModelChatMessage("tool", [new ModelToolResult(call.CallId, JsonSerializer.SerializeToElement("Sunny, 21 degrees"))]));

        var second = await client.GetResponse(new ModelChatRequest(conversation, options));

        Text(second.Messages.SelectMany(message => message.Contents)).Should().NotBeNullOrWhiteSpace();

        var chats = subject.ChatRequests();
        chats.Should().HaveCount(2);
        subject.SentToolNames(chats[0]).Should().Contain("get_weather");
        subject.SentToolResult(chats[1], call.CallId).Should().Be("Sunny, 21 degrees");
    }

    [Fact]
    public async Task Returns_structured_output_where_claimed()
    {
        if (!Claims.StructuredOutput)
        {
            return;
        }

        var subject = Start(ConformanceScenarios.StructuredOutput);
        var schema = JsonSerializer.SerializeToElement(new { type = "object", properties = new { city = new { type = "string" }, summary = new { type = "string" } } });
        var options = new ModelChatOptions { ResponseFormat = "json", ResponseSchema = schema, ResponseSchemaName = "weather_report" };

        var response = await subject.CreateChatClient().GetResponse(Prompt(StructuredPrompt) with { Options = options });
        var report = JsonSerializer.Deserialize<WeatherReport>(Text(response.Messages.SelectMany(message => message.Contents)), JsonSerializerOptions.Web);

        report.Should().NotBeNull();
        report!.City.Should().Be("Paris");

        subject.SentStructuredFormat(subject.ChatRequests().Single())
            .Should().Be(new StructuredFormat(StructuredFormatKind.JsonSchema, subject.Wire.NamesSchemas ? "weather_report" : null));
    }

    [Fact]
    public async Task A_bot_set_to_structured_output_asks_for_a_json_object_and_any_other_bot_does_not()
    {
        var plain = Start(ConformanceScenarios.PlainReply);
        var structured = Start(ConformanceScenarios.PlainReply);
        var settings = new ModelSettings { StructuredOutput = true };

        await plain.CreateChatClient().GetResponse(Prompt(GreetingPrompt));
        var asked = () => structured.Provider.CreateChatClient(structured.Connection, structured.ApiKey, structured.ModelId, settings).GetResponse(Prompt(GreetingPrompt));

        plain.SentStructuredFormat(plain.ChatRequests().Single()).Kind
            .Should().Be(StructuredFormatKind.None, "a bot that was not set to it sends no response format");

        if (Claims.JsonObject)
        {
            await asked();
            structured.SentStructuredFormat(structured.ChatRequests().Single()).Kind.Should().Be(StructuredFormatKind.JsonObject);
        }
        else
        {
            var failure = (await FluentActions.Awaiting(asked).Should().ThrowAsync<ModelProviderException>()).Which;
            failure.Failure.Should().Be(ModelFailure.Rejected);
            failure.Message.Should().Contain("JSON");
            structured.ChatRequests().Should().BeEmpty("a provider that takes no bare JSON request is not sent one");
        }
    }

    [Fact]
    public async Task Returns_reasoning_text_where_claimed()
    {
        if (!Claims.ReasoningText)
        {
            return;
        }

        var subject = Start(ConformanceScenarios.ReasoningText);
        var client = subject.CreateChatClient();

        var whole = await client.GetResponse(Prompt(ReasoningPrompt));

        ReasoningText(whole.Messages.SelectMany(message => message.Contents)).Should().NotBeNullOrWhiteSpace();
        Text(whole.Messages.SelectMany(message => message.Contents)).Should().NotBeNullOrWhiteSpace();

        List<ModelChatUpdate> updates = [];

        await foreach (var update in client.GetStreamingResponse(Prompt(ReasoningPrompt)))
        {
            updates.Add(update);
        }

        ReasoningText(updates.SelectMany(update => update.Contents)).Should().NotBeNullOrWhiteSpace();
        Text(updates.SelectMany(update => update.Contents)).Should().NotBeNullOrWhiteSpace();
    }

    [Fact]
    public async Task Sends_protected_reasoning_back_unchanged_in_a_tool_loop_where_claimed()
    {
        if (!Claims.ProtectedReasoning)
        {
            return;
        }

        var subject = Start(ConformanceScenarios.ProtectedReasoning);
        var client = subject.CreateChatClient();
        var options = new ModelChatOptions { Tools = [new ModelTool("get_weather", "Weather for a city", JsonSerializer.SerializeToElement(new { type = "object", properties = new { city = new { type = "string" } } }))] };
        List<ModelChatMessage> conversation = [new("user", [new ModelText(WeatherPrompt)])];

        var first = await client.GetResponse(new ModelChatRequest(conversation, options));
        var contents = first.Messages.SelectMany(message => message.Contents).ToList();
        var reasoning = contents.OfType<ModelReasoning>().Where(item => item.ProtectedData is not null).Select(item => item.ProtectedData!).ToList();
        var call = contents.OfType<ModelToolCall>().Single();

        reasoning.Should().NotBeEmpty("the reply carries protected reasoning");

        conversation.AddRange(first.Messages);
        conversation.Add(new ModelChatMessage("tool", [new ModelToolResult(call.CallId, JsonSerializer.SerializeToElement("Sunny, 21 degrees"))]));
        await client.GetResponse(new ModelChatRequest(conversation, options));

        var chats = subject.ChatRequests();
        chats.Should().HaveCount(2);
        subject.SentProtectedReasoning(chats[0]).Should().BeEmpty("nothing was there to send back on the first call");
        subject.SentProtectedReasoning(chats[1]).Should().Equal(reasoning, "the provider needs its own reasoning back exactly as it gave it");
    }

    [Fact]
    public async Task Reports_cached_input_as_part_of_input_where_claimed()
    {
        if (!Claims.CachedUsage)
        {
            return;
        }

        var subject = Start(ConformanceScenarios.CachedUsage);

        var response = await subject.CreateChatClient().GetResponse(Prompt(GreetingPrompt));

        response.Usage.Should().NotBeNull();
        response.Usage!.CachedInputTokens.Should().BePositive();
        response.Usage.InputTokens.Should().BeGreaterThanOrEqualTo(response.Usage.CachedInputTokens!.Value, "input tokens include the cached ones");
    }

    [Fact]
    public async Task Sends_a_pdf_as_a_document_where_claimed()
    {
        if (!Claims.PdfInput)
        {
            return;
        }

        var subject = Start(ConformanceScenarios.PdfInput);
        var pdf = Encoding.ASCII.GetBytes(SamplePdf);
        var request = new ModelChatRequest(
            [new ModelChatMessage("user", [new ModelText(PdfPrompt), new ModelData(pdf, "application/pdf")])],
            new ModelChatOptions());

        var response = await subject.CreateChatClient().GetResponse(request);

        Text(response.Messages.SelectMany(message => message.Contents)).Should().NotBeNullOrWhiteSpace();
        subject.SentPdfs(subject.ChatRequests().Single()).Should().Equal([Convert.ToBase64String(pdf)], "the PDF goes as itself, not as its text");
    }

    #endregion

    #region Failures

    [Fact]
    public async Task Maps_a_rate_limit_to_retry_later()
    {
        var subject = Start(ConformanceScenarios.RateLimited);

        var failure = (await FluentActions
            .Awaiting(() => subject.CreateChatClient().GetResponse(Prompt(GreetingPrompt)))
            .Should().ThrowAsync<ModelProviderException>()).Which;

        failure.Failure.Should().Be(ModelFailure.RetryLater);
        failure.RetryAfter.Should().NotBeNull();
        failure.Message.Should().NotContain(subject.ApiKey);
        failure.InnerException.Should().BeNull("the vendor's exception stays inside the adapter");
    }

    [Fact]
    public async Task Maps_a_rate_limit_while_streaming_to_retry_later()
    {
        var subject = Start(ConformanceScenarios.RateLimited);

        var failure = (await FluentActions
            .Awaiting(() => Drain(subject.CreateChatClient().GetStreamingResponse(Prompt(GreetingPrompt))))
            .Should().ThrowAsync<ModelProviderException>()).Which;

        failure.Failure.Should().Be(ModelFailure.RetryLater);
    }

    [Fact]
    public async Task A_context_length_refusal_is_recognized()
    {
        var subject = Start("context_length_exceeded");
        var failure = (await FluentActions.Awaiting(() => subject.CreateChatClient().GetResponse(Prompt(GreetingPrompt)))
            .Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Failure.Should().Be(ModelFailure.TooLong);
    }

    [Fact]
    public async Task Maps_an_invalid_key_to_a_setup_message()
    {
        var subject = Start(ConformanceScenarios.InvalidKey);

        var failure = (await FluentActions
            .Awaiting(() => subject.CreateChatClient().GetResponse(Prompt(GreetingPrompt)))
            .Should().ThrowAsync<ModelProviderException>()).Which;

        failure.Failure.Should().Be(ModelFailure.InvalidKey);
        failure.Message.Should().Contain("key");
        failure.Message.Should().NotContain(subject.ApiKey);
        failure.InnerException.Should().BeNull("the vendor's exception stays inside the adapter");
    }

    [Fact]
    public async Task Reports_an_invalid_key_when_testing_the_connection()
    {
        var subject = Start(ConformanceScenarios.InvalidKey);

        var result = await subject.Provider.TestConnection(subject.Connection, subject.ApiKey, CancellationToken.None);

        result.Succeeded.Should().BeFalse();
        result.Failure.Should().Be(ModelFailure.InvalidKey);
        result.Message.Should().Contain("key").And.NotContain(subject.ApiKey);
    }

    #endregion

    #region Description

    [Fact]
    public async Task A_provider_describes_itself_with_a_kind_a_name_and_rules_that_match_its_behavior()
    {
        var subject = Start(ConformanceScenarios.PlainReply);
        var provider = subject.Provider;
        var descriptor = provider.Descriptor;

        descriptor.Kind.Should().Be(provider.Kind).And.NotBeNullOrWhiteSpace();
        descriptor.DisplayName.Should().NotBeNullOrWhiteSpace();
        (descriptor.AddressRule is ModelAddressRule.Fixed).Should().Be(provider.FixedAddress is not null, "a fixed address is what makes the rule fixed");

        if (descriptor.AddressRule is ModelAddressRule.Fixed)
        {
            descriptor.AddressHint.Should().BeNull("a connection of a fixed kind has no address field");
            (descriptor.NamedProviders ?? []).Should().BeEmpty("a fixed kind has one address, so there is nothing to pick by name");
        }

        if (descriptor.KeyRule is ModelKeyRule.None)
        {
            descriptor.KeyHint.Should().BeNull("a connection of a keyless kind has no key field");
        }

        var withoutKey = () => provider.CreateChatClient(subject.Connection, null, subject.ModelId, new ModelSettings()).GetResponse(Prompt(GreetingPrompt));

        if (descriptor.KeyRule is ModelKeyRule.Required)
        {
            var failure = (await FluentActions.Awaiting(withoutKey).Should().ThrowAsync<ModelProviderException>()).Which;
            failure.Failure.Should().Be(ModelFailure.InvalidKey);
            failure.Message.Should().Contain("key");
        }
        else
        {
            await FluentActions.Awaiting(withoutKey).Should().NotThrowAsync("a provider whose key is optional or absent answers without one");
        }
    }

    #endregion

    #region Protocol Fixtures

    private static ModelChatRequest Prompt(string text) => new([new ModelChatMessage("user", [new ModelText(text)])], new ModelChatOptions());

    private static string Text(IEnumerable<ModelContent> contents) => string.Concat(contents.OfType<ModelText>().Select(content => content.Text));

    /// <summary>Inspects the owned content graph, not just a vendor's optional raw-object slot.</summary>
    private static IEnumerable<object> VendorTypesIn(ModelChatResponse response) =>
        response.Messages.SelectMany(message => message.Contents).Where(IsVendor);

    private static IEnumerable<object> VendorTypesIn(ModelChatUpdate update) => update.Contents.Where(IsVendor);

    private static bool IsVendor(object value) => value.GetType().Assembly != typeof(ModelContent).Assembly;

    private static async Task Drain(IAsyncEnumerable<ModelChatUpdate> updates)
    {
        await foreach (var update in updates)
        {
            update.Contents.Should().NotBeNull();
        }
    }

    private static string ReasoningText(IEnumerable<ModelContent> contents) =>
        string.Concat(contents.OfType<ModelReasoning>().Select(reasoning => reasoning.Text));

    private sealed record WeatherReport(string City, string Summary);

    #endregion
}
