namespace Drover.Domain.Sandboxes;

/// <summary>Outbound network for a sandbox. <paramref name="AllowedHosts"/> is read only for <see cref="NetworkAccess.Allowlist"/>.</summary>
public sealed record NetworkPolicy(NetworkAccess Access, IReadOnlyList<string> AllowedHosts)
{
    #region Public Methods

    /// <summary>
    /// The same rules with the hosts trimmed, lower-cased, without duplicates, in ordinal order, so two policies that
    /// allow the same hosts are the same policy. A policy that does not name an allowlist carries no hosts, and null
    /// hosts are dropped rather than trusted, so a record read from anywhere can be normalized safely.
    /// </summary>
    public NetworkPolicy Normalized()
    {
        if (Access is not NetworkAccess.Allowlist)
        {
            return this with { AllowedHosts = [] };
        }

        return this with { AllowedHosts = [.. NormalizeHosts(AllowedHosts)] };
    }

    #endregion

    #region Private Methods

    private static IEnumerable<string> NormalizeHosts(IReadOnlyList<string>? hosts) =>
        (hosts ?? [])
            .OfType<string>()
            .Select(host => host.Trim().ToLowerInvariant())
            .Where(host => host.Length > 0)
            .Distinct(StringComparer.Ordinal)
            .Order(StringComparer.Ordinal);

    #endregion
}
