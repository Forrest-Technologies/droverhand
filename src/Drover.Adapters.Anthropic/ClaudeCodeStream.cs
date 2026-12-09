namespace Drover.Adapters.Anthropic;

/// <summary>
/// Reads one turn's lines from the runner into Drover's updates. The tool forwards the provider's own stream events
/// (<c>message_start</c>, content blocks and their deltas, <c>message_delta</c>, <c>message_stop</c>); a tool call is
/// taken from its block, its name mapped back to the bot's, and the turn ends at the first <c>message_stop</c>, before
/// the tool refuses the call itself. A plan limit (<c>rate_limit_event</c>), a failed reply (an assistant line with an
/// <c>error</c>) and a result with no reply are failures in Drover's words; none carries what the tool printed.
/// </summary>
internal sealed class ClaudeCodeStream(ClaudeCodeTurn turn, string modelId, TimeProvider time)
{
    #region Private Fields

    /// <summary>The wait when the provider names none.</summary>
    public static readonly TimeSpan DefaultWait = TimeSpan.FromSeconds(30);

    /// <summary>The most a tool call's arguments may hold.</summary>
    private const int MostArgumentChars = 1024 * 1024;

    private readonly Dictionary<long, Block> blocks = [];

    private bool begun;

    private string? messageId;

    private string? model;

    private long? inputTokens;

    private long? cachedTokens;

    private long? outputTokens;

    private string? stopReason;

    private DateTimeOffset? resetsAt;

    #endregion

    #region Properties

    /// <summary>True once the reply has ended.</summary>
    public bool Finished { get; private set; }

    #endregion

    #region Public Methods

    /// <summary>The updates one line makes, or a <see cref="ModelProviderException"/> when it says the turn failed.</summary>
    public List<ModelChatUpdate> Read(string line)
    {
        if (string.IsNullOrWhiteSpace(line) || Finished)
        {
            return [];
        }

        var message = Parse(line);

        return Text(message["type"]) switch
        {
            "stream_event" when message["event"] is JsonObject streamed => Event(streamed),
            "rate_limit_event" => Limit(message["rate_limit_info"] as JsonObject),
            "assistant" => Failed(message),
            "result" => Result(message),
            _ => [],
        };
    }

    /// <summary>Called when the runner's answer ends: a turn that ended with no reply is a failure.</summary>
    public void End()
    {
        if (!Finished)
        {
            throw new ModelProviderException(ModelFailure.Unreachable, "The Claude runner ended the turn before Claude replied. Try again.");
        }
    }

    #endregion

    #region Private Methods

    private List<ModelChatUpdate> Event(JsonObject streamed)
    {
        switch (Text(streamed["type"]))
        {
            case "message_start" when streamed["message"] is JsonObject started:
                if (begun)
                {
                    // One turn is one reply. A second would repeat what was already streamed.
                    throw new ModelProviderException(ModelFailure.Unreachable, "The Claude runner sent a second reply in one turn. Try again.");
                }

                begun = true;
                messageId = Text(started["id"]);
                model = Text(started["model"]);
                Count(started["usage"] as JsonObject);
                return [];
            case "content_block_start" when streamed["content_block"] is JsonObject block:
                return Start(Number(streamed["index"]) ?? blocks.Count, block);
            case "content_block_delta" when streamed["delta"] is JsonObject delta:
                return Delta(Number(streamed["index"]) ?? -1, delta);
            case "content_block_stop":
                return Stop(Number(streamed["index"]) ?? -1);
            case "message_delta":
                stopReason = Text(streamed["delta"]?["stop_reason"]) ?? stopReason;
                Count(streamed["usage"] as JsonObject);
                return [];
            case "message_stop":
                Finished = true;
                return [Update([.. Usage()]) with { FinishReason = Reason() }];
            case "error":
                throw Failure(Text(streamed["error"]?["type"]), null, null);
            default:
                return [];
        }
    }

    private List<ModelChatUpdate> Start(long index, JsonObject block)
    {
        var type = Text(block["type"]);
        blocks[index] = new Block(type, Text(block["id"]), Text(block["name"]));

        return type == "text" && Text(block["text"]) is { Length: > 0 } text ? [Update([new ModelText(text)])] : [];
    }

    private List<ModelChatUpdate> Delta(long index, JsonObject delta)
    {
        switch (Text(delta["type"]))
        {
            case "text_delta" when Text(delta["text"]) is { Length: > 0 } text:
                return [Update([new ModelText(text)])];
            case "input_json_delta" when blocks.TryGetValue(index, out var block) && Text(delta["partial_json"]) is { } part:
                if (block.Arguments.Length + part.Length > MostArgumentChars)
                {
                    throw ModelProviderException.FromLimit("tool call");
                }

                block.Arguments.Append(part);
                return [];
            default:
                return [];
        }
    }

    private List<ModelChatUpdate> Stop(long index)
    {
        if (!blocks.Remove(index, out var block) || block.Type != "tool_use" || block.Id is null || block.Name is null)
        {
            return [];
        }

        var name = turn.ToolName(block.Name) ?? throw ModelProviderException.FromRefusal("Claude asked for a tool this bot was not offered.");
        var arguments = block.Arguments.Length == 0 ? "{}" : block.Arguments.ToString();
        return [Update([new ModelToolCall(block.Id, name, ParseElement(arguments))])];
    }

    private List<ModelChatUpdate> Limit(JsonObject? info)
    {
        if (info is null)
        {
            return [];
        }

        if (Number(info["resetsAt"]) is { } reset)
        {
            resetsAt = DateTimeOffset.FromUnixTimeSeconds(reset);
        }

        return Text(info["status"]) == "rejected" ? throw PlanLimit() : [];
    }

    /// <summary>An assistant line is forwarded only when its reply failed.</summary>
    private List<ModelChatUpdate> Failed(JsonObject message)
    {
        if (Text(message["error"]) is not { } error)
        {
            return [];
        }

        if (error == "max_output_tokens")
        {
            stopReason = "max_tokens";
            return [];
        }

        var said = message["message"]?["content"] is JsonArray content
            ? string.Concat(content.Select(block => Text(block?["text"])))
            : string.Empty;
        throw Failure(error, Text(message["api_error"]), said);
    }

    private List<ModelChatUpdate> Result(JsonObject result)
    {
        if (Finished)
        {
            return [];
        }

        if (stopReason is not null)
        {
            Finished = true;
            return [Update([.. Usage()]) with { FinishReason = Reason() }];
        }

        throw Number(result["api_error_status"]) is { } status
            ? ModelProviderException.FromStatus((int)status, status == 429 ? Wait() : null)
            : new ModelProviderException(ModelFailure.Rejected, "Claude ended the turn without a reply.");
    }

    /// <summary>The failure a failed reply names, in Drover's words.</summary>
    private ModelProviderException Failure(string? error, string? apiError, string? said)
    {
        if (apiError == "message_over_context_limit"
            || error is "invalid_request_error" or "invalid_request" && said?.Contains("too long", StringComparison.OrdinalIgnoreCase) == true)
        {
            return new ModelProviderException(ModelFailure.TooLong, "The conversation is too long for this Claude model.");
        }

        if (apiError == "usage_limit_reached")
        {
            return PlanLimit();
        }

        return error switch
        {
            "authentication_failed" or "oauth_org_not_allowed" or "authentication_error" => ClaudeCodeProvider.SignedOut(),
            "rate_limit" or "rate_limit_error" => PlanLimit(),
            "overloaded" or "overloaded_error" => new ModelProviderException(ModelFailure.RetryLater, "Claude is overloaded right now. Try again in a moment.", DefaultWait),
            "billing_error" => new ModelProviderException(ModelFailure.OutOfCredit, "Claude says this plan has no usage left for the request, or its billing needs attention. Check the plan at claude.ai."),
            "server_error" or "api_error" => new ModelProviderException(ModelFailure.Unreachable, "Claude failed on its side. Try again shortly."),
            "model_not_found" or "not_found_error" => ModelProviderException.FromRefusal($"Claude does not offer the model {modelId} on this plan."),
            "account_on_hold" or "verification_required" => ModelProviderException.FromRefusal("Claude has put this account on hold or needs it verified. Check the account at claude.ai."),
            _ => ModelProviderException.FromRefusal("Claude refused the request."),
        };
    }

    private ModelProviderException PlanLimit() =>
        new(ModelFailure.RetryLater, "This Claude plan has reached a usage limit. Try again when it resets.", Wait()) { HttpStatus = 429 };

    /// <summary>Until the limit resets, as the last plan limit the tool reported says, or the default wait.</summary>
    private TimeSpan Wait() =>
        resetsAt is { } reset && reset - time.GetUtcNow() is { } left && left > TimeSpan.Zero ? left : DefaultWait;

    private void Count(JsonObject? usage)
    {
        if (usage is null)
        {
            return;
        }

        if (Number(usage["input_tokens"]) is { } input)
        {
            var read = Number(usage["cache_read_input_tokens"]) ?? 0;
            var written = Number(usage["cache_creation_input_tokens"]) ?? 0;
            inputTokens = input + read + written;
            cachedTokens = read;
        }

        outputTokens = Number(usage["output_tokens"]) ?? outputTokens;
    }

    private IEnumerable<ModelContent> Usage()
    {
        if (inputTokens is not null || outputTokens is not null)
        {
            yield return new ModelTokenUsage(inputTokens, outputTokens, (inputTokens ?? 0) + (outputTokens ?? 0)) { CachedInputTokens = cachedTokens };
        }
    }

    /// <summary>Why the reply ended, in the words every model client uses.</summary>
    private string Reason() => stopReason switch
    {
        "tool_use" => "tool_calls",
        "max_tokens" or "model_context_window_exceeded" => "length",
        "refusal" => "content_filter",
        _ => "stop",
    };

    private ModelChatUpdate Update(List<ModelContent> contents) => new(contents)
    {
        ResponseId = messageId,
        MessageId = messageId,
        ModelId = model ?? modelId,
        Role = "assistant",
    };

    private static JsonObject Parse(string line)
    {
        try
        {
            return JsonNode.Parse(line) as JsonObject ?? throw ModelProviderException.FromMalformedResponse();
        }
        catch (JsonException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
    }

    private static JsonElement ParseElement(string json)
    {
        try
        {
            return JsonElement.Parse(json);
        }
        catch (JsonException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
    }

    private static string? Text(JsonNode? node) => node?.GetValueKind() == JsonValueKind.String ? node.GetValue<string>() : null;

    private static long? Number(JsonNode? node) =>
        node?.GetValueKind() == JsonValueKind.Number && node.AsValue().TryGetValue<long>(out var number) ? number : null;

    #endregion

    #region Nested Types

    private sealed record Block(string? Type, string? Id, string? Name)
    {
        public StringBuilder Arguments { get; } = new();
    }

    #endregion
}
