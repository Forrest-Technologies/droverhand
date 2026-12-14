namespace Drover.Adapters.OpenAICompatible;

/// <summary>Sanitizes SDK, transport and resilience failures at the provider boundary.</summary>
internal static class ProtocolFailureMapping
{
    #region Failure Mapping

    /// <summary>
    /// Finds the failure Drover understands anywhere in the exception chain. The vendor's own exception is not
    /// kept as the inner exception, so no vendor type leaves the adapter.
    /// </summary>
    internal static bool TryMap(Exception exception, out ModelProviderException mapped)
    {
        if (exception is OperationCanceledException)
        {
            mapped = null!;
            return false;
        }

        if (FindRefusal(exception) is { } refusal)
        {
            mapped = refusal;

            return true;
        }

        for (var current = exception; current is not null; current = current.InnerException)
        {
            var found = Describe(current);

            if (found is not null)
            {
                mapped = found;

                return true;
            }
        }

        mapped = null!;

        return false;
    }

    /// <summary>A refusal by policy wins over whatever wrapped it, because the wrapper only says "no response".</summary>
    internal static ModelProviderException? FindRefusal(Exception exception)
    {
        for (var current = exception; current is not null; current = current.InnerException)
        {
            if (current is OutboundBlockedException blocked)
            {
                return ModelProviderException.FromRefusal(blocked.Message);
            }
        }

        return null;
    }

    internal static TimeSpan? ParseRetryAfter(string? value, DateTimeOffset now)
    {
        if (int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out var seconds))
        {
            return TimeSpan.FromSeconds(seconds);
        }

        if (DateTimeOffset.TryParse(value, CultureInfo.InvariantCulture, DateTimeStyles.None, out var date))
        {
            return date > now ? date - now : TimeSpan.Zero;
        }

        return null;
    }

    private static ModelProviderException? Describe(Exception exception) =>
        exception switch
        {
            ClientResultException failure when PlanFailures.Read(failure.GetRawResponse()?.Content) is { } plan => plan,
            ClientResultException { Status: 400 } failure when ProviderRefusalReason.IsContextTooLong(failure.GetRawResponse()?.Content) =>
                new ModelProviderException(ModelFailure.TooLong, "The provider says this conversation is longer than the model can read.") { HttpStatus = 400 },
            ClientResultException failure => Refused(failure),
            BrokenCircuitException => ModelProviderException.FromCircuitOpen(),
            TimeoutRejectedException => ModelProviderException.FromTimeout(),
            HttpRequestException or HttpIOException or JsonException => ModelProviderException.FromNetwork(),
            _ => null,
        };

    /// <summary>
    /// A refusal that is the request's fault (any 4xx but the key, credit and rate answers) carries the provider's
    /// sanitized reason, so an admin can see which field or setting it objected to without replaying the request.
    /// </summary>
    private static ModelProviderException Refused(ClientResultException failure)
    {
        var mapped = ModelProviderException.FromStatus(failure.Status, ReadRetryAfter(failure));
        return failure.Status is >= 400 and < 500 and not (401 or 402 or 403 or 429)
            ? mapped.WithReason(ProviderRefusalReason.Read(failure.GetRawResponse()?.Content))
            : mapped;
    }

    private static TimeSpan? ReadRetryAfter(ClientResultException failure) =>
        failure.GetRawResponse()?.Headers.TryGetValue("Retry-After", out var value) == true
            ? ParseRetryAfter(value, DateTimeOffset.UtcNow)
            : null;

    #endregion

}
