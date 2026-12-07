namespace Drover.Domain.Phone;

/// <summary>
/// Raised when a phone call cannot be placed or read. The message says what a person can act on and never carries
/// the API key. A refusal is not a transient failure: it is never retried and says nothing about the provider's health.
/// </summary>
public sealed class PhoneCallerException(
    PhoneCallerFailure failure,
    string message,
    Exception? inner = null)
    : Exception(message, inner)
{
    #region Properties

    /// <summary>Why the call failed, in the terms the rest of Drover acts on.</summary>
    public PhoneCallerFailure Failure { get; } = failure;

    #endregion
}
