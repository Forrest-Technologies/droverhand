namespace Drover.Engine.Sandboxes;

/// <summary>
/// Whether this server has a sandbox provider, and what it can do. A server without one has no sandbox tools, and the
/// bot editor and the status page say so. Nothing here names the provider or holds its key.
/// </summary>
public sealed class SandboxAvailability(IEnumerable<ISandboxProvider> providers, IEnumerable<ISandboxReadiness>? readiness = null)
{
    #region Private Fields

    private readonly ISandboxProvider? provider = OnlyProvider(providers);

    private int leftAtPreviousProvider;

    #endregion

    #region Constants

    public const string MoreThanOneProvider =
        "More than one sandbox provider is registered. A server uses exactly one. Check Drover:Sandbox:Provider.";

    #endregion

    #region Properties

    public bool IsConfigured => Capabilities is not null;

    /// <summary>
    /// What the server's provider can do, or null when the server has none. Read from the provider each time: one that
    /// learns what it can do after the server starts, such as the Docker adapter finding its own container, says so here.
    /// </summary>
    public SandboxCapabilities? Capabilities => provider?.Capabilities;

    /// <summary>
    /// How many sandboxes made by a provider this server no longer uses were taken out of use since the server started.
    /// They may still exist at that provider, which this server cannot reach.
    /// </summary>
    public int LeftAtPreviousProvider => Volatile.Read(ref leftAtPreviousProvider);

    /// <summary>
    /// Whether the provider can give a sandbox a screen. A server with no provider has nothing to narrow, so this is
    /// true there and <see cref="IsConfigured"/> says there are no sandboxes at all.
    /// </summary>
    public bool OffersDesktop => Capabilities?.Desktop ?? true;

    /// <summary>Whether pausing a sandbox keeps its running programs. True on a server with no provider.</summary>
    public bool PauseKeepsProcesses => Capabilities?.PauseKeepsProcesses ?? true;

    #endregion

    #region Public Methods

    /// <summary>
    /// Whether the provider can enforce a network setting. True on a server with no provider, for the same reason as
    /// <see cref="OffersDesktop"/>.
    /// </summary>
    public bool OffersNetwork(NetworkAccess access) => Capabilities?.Networks.Contains(access) ?? true;

    /// <summary>
    /// Why the provider cannot make a sandbox right now, in words a person can act on, or null when it can or when the
    /// provider has nothing to report. Asks the provider, which may answer from a short memory.
    /// </summary>
    public async Task<string?> Problem(CancellationToken cancellationToken)
    {
        foreach (var check in readiness ?? [])
        {
            if (await check.Problem(cancellationToken) is { } problem)
            {
                return problem;
            }
        }

        return null;
    }

    /// <summary>A sentence from the provider about what it cannot do on this server and why, or null.</summary>
    public string? Note => (readiness ?? []).Select(check => check.Note).FirstOrDefault(note => note is not null);

    /// <summary>Notes one more sandbox of a previous provider taken out of use.</summary>
    public void CountLeftAtPreviousProvider() => Interlocked.Increment(ref leftAtPreviousProvider);

    /// <summary>The server's one provider, or null. Two stop the server: a broker would get whichever was added last.</summary>
    public static ISandboxProvider? OnlyProvider(IEnumerable<ISandboxProvider> providers) =>
        providers.Take(2).ToList() switch
        {
            [] => null,
            [var only] => only,
            _ => throw new InvalidOperationException(MoreThanOneProvider),
        };

    #endregion
}
