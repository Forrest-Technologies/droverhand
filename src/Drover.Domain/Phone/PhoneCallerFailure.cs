namespace Drover.Domain.Phone;

/// <summary>Why a phone call could not be placed or read, in the terms the rest of Drover acts on.</summary>
public enum PhoneCallerFailure
{
    /// <summary>
    /// The key is missing, wrong, or revoked. The owner checks the key on the phone connection and saves it
    /// again.
    /// </summary>
    InvalidKey,

    /// <summary>The number is not a dialable E.164 number.</summary>
    InvalidNumber,

    /// <summary>No call with the given id exists for this key.</summary>
    NotFound,

    /// <summary>The provider is limiting requests. Try again after a short wait.</summary>
    RateLimited,

    /// <summary>The provider could not be reached or failed on its side in a way that is not retryable as-is.</summary>
    ProviderError,

    /// <summary>
    /// The provider could not be reached at all: the network, the address, or the connection dropped.
    /// </summary>
    NetworkError,

    /// <summary>
    /// The number is refused before any call is placed: an emergency number, or a premium-rate number. A bot must
    /// never dial either, whatever the space or the bot asks for.
    /// </summary>
    Refused,
}
