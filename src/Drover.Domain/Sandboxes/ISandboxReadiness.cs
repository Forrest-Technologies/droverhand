namespace Drover.Domain.Sandboxes;

/// <summary>
/// A provider that can say, without making a sandbox, why it cannot be used right now. The status page reads it. A
/// provider whose only dependency is a remote service with a key has nothing to add and does not implement it.
/// </summary>
public interface ISandboxReadiness
{
    /// <summary>Words a person can act on, or null when sandboxes can be made. May answer from a short memory.</summary>
    Task<string?> Problem(CancellationToken cancellationToken);

    /// <summary>
    /// A sentence about something the provider cannot do on this server that is not a fault, such as a network setting
    /// it cannot offer here and why, or null. The status page shows it beside a sandbox that works.
    /// </summary>
    string? Note => null;
}
