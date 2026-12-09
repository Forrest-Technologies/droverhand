namespace Drover.Domain.Sandboxes;

/// <summary>
/// The credential a sandbox presents to Drover's egress proxy. It names one sandbox and is made from the server's own
/// key ring, so it needs no column and survives a restart, and it grants nothing the sandbox does not already have:
/// use of the proxy, under that sandbox's network rules. Whether it still works is the proxy's check of the sandbox's
/// state, so a retired or destroyed sandbox's token stops working at once.
/// </summary>
public interface IEgressTokens
{
    /// <summary>A token for the sandbox. Each call may return a different one; every one verifies.</summary>
    string Issue(Guid sandboxId);

    /// <summary>True when <paramref name="token"/> was issued for exactly this sandbox. Never throws.</summary>
    bool Verify(Guid sandboxId, string token);
}
