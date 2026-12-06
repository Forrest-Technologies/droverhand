namespace Drover.Contracts.Permissions;

/// <summary>
/// A space's approval level: which calls on a tool granted Ask still need a person, for every bot that has not chosen
/// a level of its own. <paramref name="Level"/> is <c>writes</c>, <c>purchases</c> or <c>never</c>. <paramref name="Locked"/>
/// true keeps every bot at least this careful. <paramref name="Available"/> lists the levels this server lets a space
/// choose, strictest first. <paramref name="InForce"/> is the level that decides for bots that follow the space: the
/// stored level, or the server's loosest when the server has since become stricter than what was saved.
/// </summary>
public sealed record SpaceApprovalsResponse(string Level, bool Locked, IReadOnlyList<string> Available, string InForce);

/// <summary>Sets a space's approval level and whether bots may choose a looser one. Owners and admins only.</summary>
public sealed record SetSpaceApprovalsRequest(string Level, bool Locked);
