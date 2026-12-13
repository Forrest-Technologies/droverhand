namespace Drover.Adapters.Tests;

/// <summary>
/// A Venice refusal says which field or setting it objected to, keeps its HTTP status through the Venice wrapper, and
/// never repeats the person's input.
/// </summary>
public sealed class VeniceRefusalTests
{
    #region Private Fields

    private const string Echo = "PRIVATE-INPUT-ECHO";

    #endregion

    #region Refusal Reason

    [Fact]
    public async Task A_refused_request_names_the_fields_venice_objected_to()
    {
        var failure = await Refusal("request_refused", stream: false);

        failure.Failure.Should().Be(ModelFailure.Rejected);
        failure.HttpStatus.Should().Be(400);
        failure.Message.Should().StartWith("The provider refused the request (HTTP 400): Invalid request parameters");
        failure.Message.Should().Contain("tools.41.function.name: String must contain at most 64 character(s)");
        failure.Message.Should().Contain("reasoning_effort: Invalid enum value. Expected 'none' | 'low' | 'high' | 'max'");
        failure.ProviderReason.Should().NotBeNull();
        failure.InnerException.Should().BeNull("the vendor's exception stays inside the adapter");
    }

    [Fact]
    public async Task A_refused_streaming_request_names_the_fields_too()
    {
        var failure = await Refusal("request_refused", stream: true);

        failure.HttpStatus.Should().Be(400);
        failure.Message.Should().Contain("tools.41.function.name");
    }

    [Theory]
    [InlineData("request_refused")]
    [InlineData("request_refused_echo")]
    public async Task The_value_a_provider_repeats_back_is_never_in_the_failure(string fixture)
    {
        foreach (var stream in new[] { false, true })
        {
            var failure = await Refusal(fixture, stream);

            failure.Message.Should().NotContain(Echo);
            (failure.ProviderReason ?? string.Empty).Should().NotContain(Echo);
        }
    }

    [Fact]
    public async Task An_openai_shaped_refusal_shows_its_code_and_parameter_but_not_its_message()
    {
        var failure = await Refusal("request_refused_echo", stream: false);

        failure.Message.Should().Be("The provider refused the request (HTTP 400): invalid_value (messages[1].content)");
    }

    [Fact]
    public async Task A_venice_context_length_refusal_is_the_conversation_being_too_long()
    {
        var failure = await Refusal("context_too_long_detailed", stream: true);

        failure.Failure.Should().Be(ModelFailure.TooLong);
        failure.HttpStatus.Should().Be(400);
    }

    [Theory]
    [InlineData("not json")]
    [InlineData("""{"detail":"PRIVATE-INPUT-ECHO"}""")]
    [InlineData("""{"error":{"message":"PRIVATE-INPUT-ECHO"}}""")]
    [InlineData("""{"error":"   "}""")]
    public void A_body_with_nothing_safe_to_show_gives_no_reason(string body)
    {
        ProviderRefusalReason.Read(BinaryData.FromString(body)).Should().BeNull();
    }

    [Fact]
    public void A_field_name_that_is_not_a_plain_identifier_is_not_repeated()
    {
        var reason = ProviderRefusalReason.Read(BinaryData.FromString(
            """{"error":"Invalid","details":{"PRIVATE INPUT ECHO":{"_errors":["Required"]}}}"""));

        reason.Should().Be("Invalid: ?: Required");
    }

    [Fact]
    public void A_listed_issue_shape_is_read_as_well_as_the_field_tree()
    {
        var reason = ProviderRefusalReason.Read(BinaryData.FromString(
            """{"error":"Invalid request","details":{"issues":[{"path":["tools",3,"function","parameters"],"message":"Expected object, received string"}]}}"""));

        reason.Should().Be("Invalid request: tools.3.function.parameters: Expected object");
    }

    [Fact]
    public void Keeps_at_most_three_issues()
    {
        var reason = ProviderRefusalReason.Read(BinaryData.FromString(
            """{"error":"Invalid","details":{"a":{"_errors":["one"]},"b":{"_errors":["two"]},"c":{"_errors":["three"]},"d":{"_errors":["four"]}}}"""));

        reason.Should().Be("Invalid: a: one; b: two; c: three");
    }

    #endregion

    #region Failure Fixtures

    private static async Task<ModelProviderException> Refusal(string fixture, bool stream)
    {
        var client = VeniceRig.Start(fixture).Subject.CreateChatClient();
        var assertion = stream
            ? await FluentActions.Awaiting(() => client.StreamToEnd("Say hello.")).Should().ThrowAsync<ModelProviderException>()
            : await FluentActions.Awaiting(() => client.Ask("Say hello.")).Should().ThrowAsync<ModelProviderException>();

        return assertion.Which;
    }

    #endregion
}
