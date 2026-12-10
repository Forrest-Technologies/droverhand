namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// The connection of a live call: one WebSocket that carries JSON text messages both ways. Writes are serialized, and
/// a read and a write may overlap. It is opened through the factory's client, so the deployment's outbound checks and
/// the space's private-address rule apply to it as to any other provider request.
/// </summary>
internal sealed class VoiceSocket(ClientWebSocket socket) : IDisposable
{
    #region Private Fields

    private const int MaxEventBytes = 4 * 1024 * 1024;

    private const int MaxErrorCodeLength = 64;

    private const int MaxErrorCodeDigits = 8;

    private const int InitialReceiveBufferBytes = 64 * 1024;

    private static readonly string[] unsafeCodePrefixes = ["sk-", "key-", "bearer", "ghp_", "gho_", "xai-", "aiza"];

    private readonly SemaphoreSlim sending = new(1, 1);

    private byte[]? receiveBuffer;

    #endregion

    #region Public Methods

    public static async Task<VoiceSocket> Connect(HttpMessageInvoker client, Uri address, string? apiKey, CancellationToken cancellationToken)
    {
        var socket = new ClientWebSocket();

        foreach (var (name, value) in ProtocolKey.Headers(address, apiKey))
        {
            socket.Options.SetRequestHeader(name, value);
        }

        try
        {
            await socket.ConnectAsync(address, client, cancellationToken);
            return new VoiceSocket(socket);
        }
        catch (OperationCanceledException)
        {
            socket.Dispose();
            throw;
        }
        catch (Exception exception)
        {
            socket.Dispose();
            throw DescribeHandshake(exception);
        }
    }

    /// <summary>The address of a call: the connection's own, as a WebSocket, with <paramref name="path"/> after it.</summary>
    public static UriBuilder Address(Uri baseAddress, string path)
    {
        var builder = new UriBuilder(baseAddress) { Scheme = baseAddress.Scheme == Uri.UriSchemeHttp ? "ws" : "wss" };
        builder.Path = $"{builder.Path.TrimEnd('/')}/{path}";
        return builder;
    }

    public async ValueTask Send(object message, CancellationToken cancellationToken)
    {
        var bytes = JsonSerializer.SerializeToUtf8Bytes(message);
        await sending.WaitAsync(cancellationToken);

        try
        {
            await socket.SendAsync(bytes, WebSocketMessageType.Text, true, cancellationToken);
        }
        catch (Exception exception) when (exception is WebSocketException or IOException or ObjectDisposedException)
        {
            throw ModelProviderException.FromNetwork();
        }
        finally
        {
            sending.Release();
        }
    }


    public async ValueTask SendBase64Wrapped(
        byte[] prefix, ReadOnlyMemory<byte> payload, byte[] suffix, CancellationToken cancellationToken)
    {
        var maxEncoded = Base64.GetMaxEncodedToUtf8Length(payload.Length);
        var rented = ArrayPool<byte>.Shared.Rent(prefix.Length + maxEncoded + suffix.Length);
        try
        {
            prefix.CopyTo(rented, 0);
            Base64.EncodeToUtf8(payload.Span, rented.AsSpan(prefix.Length), out _, out var encoded);
            suffix.CopyTo(rented, prefix.Length + encoded);
            var total = prefix.Length + encoded + suffix.Length;
            await sending.WaitAsync(cancellationToken);

            try
            {
                await socket.SendAsync(rented.AsMemory(0, total), WebSocketMessageType.Text, true, cancellationToken);
            }
            catch (Exception exception) when (exception is WebSocketException or IOException or ObjectDisposedException)
            {
                throw ModelProviderException.FromNetwork();
            }
            finally
            {
                sending.Release();
            }
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(rented);
        }
    }

    /// <summary>The next whole text message, or null when the call has ended. A message past the size bound ends it.</summary>
    public async Task<JsonDocument?> Receive(CancellationToken cancellationToken)
    {
        var buffer = receiveBuffer ??= ArrayPool<byte>.Shared.Rent(InitialReceiveBufferBytes);
        var filled = 0;

        try
        {
            while (true)
            {
                if (filled == buffer.Length)
                {
                    if (buffer.Length >= MaxEventBytes)
                    {
                        throw ModelProviderException.FromLimit("call event");
                    }

                    var grown = ArrayPool<byte>.Shared.Rent(Math.Min(buffer.Length * 2, MaxEventBytes));
                    buffer.AsSpan(0, filled).CopyTo(grown);
                    ArrayPool<byte>.Shared.Return(buffer);
                    buffer = receiveBuffer = grown;
                }

                var result = await socket.ReceiveAsync(buffer.AsMemory(filled), cancellationToken);

                if (result.MessageType == WebSocketMessageType.Close)
                {
                    return null;
                }

                if (filled + result.Count > MaxEventBytes)
                {
                    throw ModelProviderException.FromLimit("call event");
                }

                filled += result.Count;

                if (!result.EndOfMessage)
                {
                    continue;
                }

                if (result.MessageType == WebSocketMessageType.Text && TryParse(buffer.AsSpan(0, filled), out var document))
                {
                    return document;
                }

                filled = 0;
            }
        }
        catch (Exception exception) when (exception is WebSocketException or IOException or ObjectDisposedException)
        {
            if (socket.State is WebSocketState.Closed or WebSocketState.CloseReceived or WebSocketState.CloseSent)
            {
                return null;
            }

            throw ModelProviderException.FromNetwork();
        }
    }

    /// <summary>The provider's error code decides the sentence. Its message is the provider's text and is dropped.</summary>
    public static RealtimeFailed DescribeError(JsonElement root)
    {
        var rawCode = root.TryGetProperty("error", out var error) && error.ValueKind == JsonValueKind.Object
            ? FirstNonEmpty(ReadString(error, "code"), ReadString(error, "type"))
            : null;
        var code = SanitizeErrorCode(rawCode);

        return code switch
        {
            "invalid_api_key" or "authentication_error" => new RealtimeFailed(
                ModelFailure.InvalidKey,
                "The provider rejected the API key. Check the key on the connection and save it again.",
                code),
            "rate_limit_exceeded" or "rate_limit_error" => new RealtimeFailed(
                ModelFailure.RetryLater,
                "The provider is limiting requests right now. Try again in a moment.",
                code),
            "insufficient_quota" or "billing_hard_limit_reached" => new RealtimeFailed(
                ModelFailure.OutOfCredit,
                "The provider says the account is out of credit.",
                code),
            "server_error" or "internal_error" or "service_unavailable" => new RealtimeFailed(
                ModelFailure.Unreachable,
                "The provider failed on its side. Try again shortly.",
                code),
            "session_expired" => new RealtimeFailed(
                ModelFailure.Rejected,
                "The speech provider ended the session because its time limit was reached. Call again to go on.",
                code),
            "model_not_found" or "invalid_model" => new RealtimeFailed(
                ModelFailure.Rejected,
                "The speech provider did not recognize the live voice model. Check Voice settings.",
                code),
            "permission_denied" or "access_denied" => new RealtimeFailed(
                ModelFailure.Rejected,
                "The speech provider does not allow this account to use this live voice model.",
                code),
            "content_filter" or "content_policy_violation" or "policy_violation" => new RealtimeFailed(
                ModelFailure.Rejected,
                "The provider blocked that part of the call under its content policy.",
                code),
            "conversation_already_has_active_response" => new RealtimeFailed(
                ModelFailure.Rejected,
                "The provider was still finishing an earlier reply. Speak again to go on.",
                code),
            "context_length_exceeded" => new RealtimeFailed(
                ModelFailure.Rejected,
                "The call ran past the speech model's context limit. Start a new call to go on.",
                code),
            { } safeCode => new RealtimeFailed(
                ModelFailure.Rejected,
                $"The provider refused part of the call ({safeCode}).",
                safeCode),
            null => new RealtimeFailed(ModelFailure.Rejected, "The provider refused part of the call."),
        };
    }

    public static bool TryReadBase64(JsonElement element, string name, out ReadOnlyMemory<byte> samples)
    {
        if (element.TryGetProperty(name, out var value)
            && value.ValueKind == JsonValueKind.String
            && value.TryGetBytesFromBase64(out var bytes)
            && bytes.Length > 0)
        {
            samples = bytes;
            return true;
        }

        samples = default;
        return false;
    }

    public static bool TryDecode(string encoded, out ReadOnlyMemory<byte> samples)
    {
        var buffer = new byte[(encoded.Length * 3 / 4) + 3];

        if (Convert.TryFromBase64String(encoded, buffer, out var written))
        {
            samples = buffer.AsMemory(0, written);
            return true;
        }

        samples = default;
        return false;
    }

    public static string? ReadString(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    public static long ReadCount(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Number
        && value.TryGetInt64(out var count) && count >= 0 ? count : 0;

    #endregion

    #region Interface Implementations

    /// <summary>Hangs up. A call has nothing to flush, so the connection is dropped without a closing exchange.</summary>
    public void Dispose()
    {
        socket.Abort();
        socket.Dispose();
        sending.Dispose();
        if (Interlocked.Exchange(ref receiveBuffer, null) is { } buffer)
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
    }

    #endregion

    #region Private Methods

    private static string? FirstNonEmpty(string? first, string? second) =>
        !string.IsNullOrWhiteSpace(first) ? first : !string.IsNullOrWhiteSpace(second) ? second : null;

    /// <summary>
    /// Keeps only short, plain provider error codes so free-form text or secret-like values never reach a sentence or
    /// server log.
    /// </summary>
    private static string? SanitizeErrorCode(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw))
        {
            return null;
        }

        var trimmed = raw.Trim();

        if (trimmed.Length > MaxErrorCodeLength || !char.IsAsciiLetter(trimmed[0]))
        {
            return null;
        }

        var lower = trimmed.ToLowerInvariant();

        if (unsafeCodePrefixes.Any(prefix => lower.StartsWith(prefix, StringComparison.Ordinal)))
        {
            return null;
        }

        var digits = 0;

        foreach (var character in lower)
        {
            if (char.IsAsciiDigit(character))
            {
                digits++;

                if (digits > MaxErrorCodeDigits)
                {
                    return null;
                }

                continue;
            }

            if (!char.IsAsciiLetter(character) && character is not ('_' or '.' or '-'))
            {
                return null;
            }
        }

        return lower;
    }

    private static bool TryParse(ReadOnlySpan<byte> payload, out JsonDocument document)
    {
        var reader = new Utf8JsonReader(payload);

        if (JsonDocument.TryParseValue(ref reader, out var parsed) && parsed.RootElement.ValueKind == JsonValueKind.Object)
        {
            document = parsed;
            return true;
        }

        parsed?.Dispose();
        document = null!;
        return false;
    }

    /// <summary>The handshake's failure in Drover's words. The provider's own text is never kept.</summary>
    private static ModelProviderException DescribeHandshake(Exception exception)
    {
        if (ProtocolFailureMapping.FindRefusal(exception) is { } refusal)
        {
            return refusal;
        }

        for (var current = exception; current is not null; current = current.InnerException)
        {
            if (current is HttpRequestException { StatusCode: { } status })
            {
                return ModelProviderException.FromStatus((int)status);
            }
        }

        return exception is WebSocketException { WebSocketErrorCode: WebSocketError.NotAWebSocket }
            ? new ModelProviderException(
                ModelFailure.Rejected,
                "The provider refused the call. Check the key on the connection and that the model takes live calls.")
            : ModelProviderException.FromNetwork();
    }

    #endregion
}
