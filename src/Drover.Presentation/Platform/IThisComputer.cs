namespace Drover.Presentation.Platform;

/// <summary>
/// What this desktop lets the bots of one space do. <see cref="ConnectorId"/> names the row the server lists for it.
/// The folders and the two switches are kept on this computer only; no server route can change them.
/// </summary>
public sealed record ThisComputerState(
    bool Shared,
    Guid? ConnectorId,
    IReadOnlyList<string> Folders,
    bool AllowRoutines,
    bool AllowShared,
    bool Busy = false,
    string? Problem = null)
{
    public static readonly ThisComputerState NotShared = new(false, null, [], false, false);
}


/// <summary>
/// The desktop app as one of the person's computers. Pressing the button picks a folder and, the first time, pairs this
/// computer with the person's own session, with no code shown. The connector runs while the app is open and the person
/// who paired it is signed in, and stops when the app closes.
/// </summary>
public interface IThisComputer
{
    event Action? Changed;

    ThisComputerState State(Guid spaceId);

    /// <summary>Asks for a folder and offers it to the space's bots, pairing this computer first when it is not yet.</summary>
    Task AddFolder(Guid spaceId);

    Task RemoveFolder(Guid spaceId, string folder);

    Task SetAllowRoutines(Guid spaceId, bool allowed);

    Task SetAllowShared(Guid spaceId, bool allowed);

    /// <summary>Stops the connector, removes this computer from the space and forgets everything kept for it.</summary>
    Task StopSharing(Guid spaceId);
}
