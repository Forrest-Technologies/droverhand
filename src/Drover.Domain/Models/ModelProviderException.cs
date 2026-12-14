namespace Drover.Domain.Models;

/// <summary>A provider call failed. The message is plain words for the person setting up the connection.</summary>
public sealed class ModelProviderException(
    ModelFailure failure,
    string message,
    TimeSpan? retryAfter = null,
    Exception? inner = null) : Exception(message, inner)
{
    #region Properties

    public ModelFailure Failure { get; } = failure;

    public TimeSpan? RetryAfter { get; } = retryAfter;

    /// <summary>The HTTP status the provider answered, where the failure came from one. A 401 and a 403 are both an invalid key to a person setting up a connection, but they are not the same to a provider.</summary>
    public int? HttpStatus { get; init; }

    public IReadOnlyDictionary<string, string> ResponseHeaders { get; init; } = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

    /// <summary>Why the provider refused, sanitized by the adapter, or null when the body said nothing safe to show.</summary>
    public string? ProviderReason { get; init; }

    #endregion

    #region Public Methods

    /// <summary>Maps an HTTP status every provider shares to a failure and a message the owner can act on.</summary>
    public static ModelProviderException FromStatus(int status, TimeSpan? retryAfter = null, Exception? inner = null) =>
        status > 0 ? Describe(status, retryAfter, inner).WithStatus(status) : Describe(status, retryAfter, inner);

    private ModelProviderException WithStatus(int status) =>
        new(Failure, Message, RetryAfter, InnerException) { HttpStatus = status, ResponseHeaders = ResponseHeaders, ProviderReason = ProviderReason };

    /// <summary>
    /// Adds why the provider refused, as the adapter read it from the error body. The reason must already be stripped
    /// of anything that can repeat the person's input: it is shown to everyone who can read the run and written to the
    /// server log.
    /// </summary>
    public ModelProviderException WithReason(string? reason) =>
        string.IsNullOrWhiteSpace(reason)
            ? this
            : new(Failure, $"{Message.TrimEnd('.')}: {reason}", RetryAfter, InnerException)
            {
                HttpStatus = HttpStatus,
                ResponseHeaders = ResponseHeaders,
                ProviderReason = reason,
            };

    private static ModelProviderException Describe(int status, TimeSpan? retryAfter, Exception? inner) =>
        status switch
        {
            // A client library reports "no response arrived" as status 0.
            <= 0 => FromNetwork(inner),
            401 or 403 => new(
                ModelFailure.InvalidKey,
                "The provider rejected the API key. Check the key on the connection and save it again.",
                inner: inner),
            402 => new(ModelFailure.OutOfCredit, "The provider says the account is out of credit.", inner: inner),
            429 => new(
                ModelFailure.RetryLater,
                "The provider is limiting requests right now. Try again in a moment.",
                retryAfter,
                inner),
            >= 500 => new(
                ModelFailure.Unreachable,
                $"The provider failed on its side (HTTP {status}). Try again shortly.",
                inner: inner),
            _ => new(ModelFailure.Rejected, $"The provider refused the request (HTTP {status}).", inner: inner),
        };

    public static ModelProviderException FromNetwork(Exception? inner = null) =>
        new(
            ModelFailure.Unreachable,
            "The provider could not be reached. Check the address and that the server is running.",
            inner: inner);

    /// <summary>The deployment or the space does not allow this call. Trying again changes nothing.</summary>
    public static ModelProviderException FromRefusal(string message) => new(ModelFailure.Rejected, message);

    /// <summary>The provider's answer is larger than the deployment accepts. Trying again changes nothing.</summary>
    public static ModelProviderException FromLimit(string what) =>
        new(ModelFailure.Rejected, $"The provider's {what} is larger than this server accepts, so it was not used.");

    /// <summary>The provider answered, but not in a shape Drover understands.</summary>
    public static ModelProviderException FromMalformedResponse() =>
        new(ModelFailure.Rejected, "The provider answered in a form DroverHand does not understand.");

    public static ModelProviderException FromTimeout() =>
        new(ModelFailure.Unreachable, "The provider took too long to answer. Try again shortly.");

    /// <summary>Calls to this provider are paused after repeated failures, so nothing was sent.</summary>
    public static ModelProviderException FromCircuitOpen() =>
        new(
            ModelFailure.RetryLater,
            "Calls to this provider are paused for a moment after repeated failures. Try again shortly.");

    #endregion
}
