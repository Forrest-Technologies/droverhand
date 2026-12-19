namespace Drover.Domain.Models;

/// <summary>
/// One person's token set for a model provider. It is stored as one JSON value in the vault, private to that person,
/// and the access token is what a call sends in place of a key. A provider that exchanges a renewable credential for
/// a shorter-lived request credential keeps the former in <see cref="RenewalAccessToken"/>. <see cref="Details"/> holds
/// only non-secret values needed to sign in again or call, such as a client id, account id, or endpoint.
/// <see cref="AccountLabel"/> is what the provider says the account is called, shown to that person only.
/// </summary>
public sealed record ModelTokens
{
    #region Properties

    public required string AccessToken { get; init; }

    public string? RefreshToken { get; init; }

    /// <summary>When the access token runs out, or null when the provider gave no end.</summary>
    public DateTimeOffset? ExpiresAt { get; init; }

    /// <summary>The longer-lived access credential used to renew or exchange the request access token, when distinct.</summary>
    public string? RenewalAccessToken { get; init; }

    /// <summary>When <see cref="RenewalAccessToken"/> runs out, or null when it has no declared end.</summary>
    public DateTimeOffset? RenewalExpiresAt { get; init; }

    public IReadOnlyList<string> Scopes { get; init; } = [];

    public string? AccountLabel { get; init; }

    public IReadOnlyDictionary<string, string> Details { get; init; } = new Dictionary<string, string>(StringComparer.Ordinal);

    #endregion

    #region Public Methods

    public override string ToString() => $"{nameof(ModelTokens)} [secret]";

    #endregion
}
