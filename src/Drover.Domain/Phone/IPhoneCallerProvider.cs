namespace Drover.Domain.Phone;

/// <summary>
/// Turns a phone connection into a caller and answers whether the key works. One implementation per provider.
/// The key is passed in by the caller and never stored here.
/// </summary>
public interface IPhoneCallerProvider
{
    /// <summary>The provider's short name, for example "bland".</summary>
    string Kind { get; }

    /// <summary>The provider's display name, for example "Bland".</summary>
    string DisplayName { get; }

    /// <summary>What this provider can do. Tools for a capability are offered only when a ready connection declares it.</summary>
    PhoneCapabilities Capabilities { get; }

    /// <summary>The address every connection of this kind uses, or null when the connection supplies its own.</summary>
    Uri? FixedAddress => null;

    /// <summary>One sentence under the key field, or null when the provider needs no key.</summary>
    string? KeyHint => null;

    /// <summary>
    /// Creates a caller for one phone connection. Failures surface as <see cref="PhoneCallerException"/>.
    /// </summary>
    IPhoneCaller CreateClient(string apiKey);

    /// <summary>
    /// Checks the key against the provider without placing a call. A key the provider rejects answers with
    /// <see cref="ConnectionTestResult.Failure"/> set to <see cref="ModelFailure.InvalidKey"/>; the key never
    /// appears in the result.
    /// </summary>
    Task<ConnectionTestResult> TestConnection(string apiKey, CancellationToken cancellationToken);
}
