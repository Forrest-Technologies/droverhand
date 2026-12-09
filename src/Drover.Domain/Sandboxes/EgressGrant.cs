namespace Drover.Domain.Sandboxes;

/// <summary>What the egress proxy may do for one sandbox right now: the network rules of its owner's bot.</summary>
/// <param name="SpaceId">The sandbox's space.</param>
/// <param name="SandboxId">The sandbox row's id.</param>
/// <param name="Network">The rules in force: the bot's setting, or <see cref="NetworkAccess.Off"/> when the deployment forbids it.</param>
public sealed record EgressGrant(Guid SpaceId, Guid SandboxId, NetworkPolicy Network);
