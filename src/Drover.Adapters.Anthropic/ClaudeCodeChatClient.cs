namespace Drover.Adapters.Anthropic;

/// <summary>
/// One model on a Claude plan connection: each call is one turn of the provider's own command line tool in the
/// person's profile in the Claude runner (<see cref="ClaudeCodeTurn"/>, <see cref="ClaudeCodeStream"/>). The reply
/// streams as the tool forwards it. Sampling settings and an output limit are not passed: the tool takes none of them.
/// </summary>
internal sealed class ClaudeCodeChatClient(
    ClaudeRunner runner,
    string profile,
    string modelId,
    ModelSettings settings,
    TimeProvider time) : IModelChatClient
{
    #region Interface Implementations

    public async Task<ModelChatResponse> GetResponse(ModelChatRequest request, CancellationToken cancellation = default)
    {
        List<ModelContent> contents = [];
        ModelTokenUsage? usage = null;
        string? finish = null;
        string? id = null;
        string? model = null;

        await foreach (var update in GetStreamingResponse(request, cancellation))
        {
            id ??= update.MessageId;
            model ??= update.ModelId;
            finish = update.FinishReason ?? finish;
            usage = update.Contents.OfType<ModelTokenUsage>().LastOrDefault() ?? usage;
            contents.AddRange(update.Contents.Where(content => content is not ModelTokenUsage));
        }

        return new ModelChatResponse([new ModelChatMessage("assistant", Joined(contents))])
        {
            Id = id,
            ModelId = model ?? modelId,
            FinishReason = finish,
            Usage = usage,
        };
    }

    public async IAsyncEnumerable<ModelChatUpdate> GetStreamingResponse(ModelChatRequest request, [EnumeratorCancellation] CancellationToken cancellation = default)
    {
        var turn = ClaudeCodeTurn.For(request, modelId, settings);
        using var response = await runner.Send(HttpMethod.Post, $"/v1/profiles/{profile}/turns", turn.Body, true, cancellation);
        Check(response);

        await using var body = await response.Content.ReadAsStreamAsync(cancellation);
        using var reader = new StreamReader(body, Encoding.UTF8);
        var stream = new ClaudeCodeStream(turn, modelId, time);

        while (await NextLine(reader, cancellation) is { } line)
        {
            foreach (var update in stream.Read(line))
            {
                yield return update;
            }

            if (stream.Finished)
            {
                // The tool would go on to refuse a tool call itself; the call is DroverHand's to run, so the turn
                // ends here and closing the answer stops the tool.
                yield break;
            }
        }

        stream.End();
    }

    public void Dispose()
    {
    }

    #endregion

    #region Private Methods

    /// <summary>An answer that is not a turn, in Drover's words.</summary>
    private static void Check(HttpResponseMessage response)
    {
        switch (response.StatusCode)
        {
            case HttpStatusCode.OK:
                return;
            case HttpStatusCode.NotFound:
                throw ClaudeCodeProvider.SignedOut();
            case HttpStatusCode.ServiceUnavailable:
                throw new ModelProviderException(ModelFailure.RetryLater, "The Claude runner is busy with other turns. Try again shortly.", TimeSpan.FromSeconds(5));
            case HttpStatusCode.BadRequest:
                throw ModelProviderException.FromRefusal("The Claude runner refused the turn as malformed.");
            default:
                throw ModelProviderException.FromStatus((int)response.StatusCode);
        }
    }

    private static async Task<string?> NextLine(StreamReader reader, CancellationToken cancellation)
    {
        try
        {
            return await reader.ReadLineAsync(cancellation);
        }
        catch (Exception failure) when (failure is IOException or HttpRequestException)
        {
            throw new ModelProviderException(ModelFailure.Unreachable, ClaudeRunner.NotReached);
        }
    }

    /// <summary>Text parts joined into one, in place, so a reply streamed in pieces reads as one text.</summary>
    private static List<ModelContent> Joined(List<ModelContent> contents)
    {
        List<ModelContent> joined = [];

        foreach (var content in contents)
        {
            if (content is ModelText text && joined is [.., ModelText last])
            {
                joined[^1] = new ModelText($"{last.Text}{text.Text}");
            }
            else
            {
                joined.Add(content);
            }
        }

        return joined;
    }

    #endregion
}
