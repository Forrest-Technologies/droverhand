namespace Drover.Server.Voice.Avatars;

/// <summary>Manages the space's Simli connection and reads its face catalog.</summary>
internal sealed class SimliConnection(AvatarKeys keys, SimliProvider provider)
{
    #region Public Methods

    public async Task<SimliSettings> Settings(Guid spaceId, Guid userId, CancellationToken cancellationToken) =>
        new(keys.Available,
            keys.Available && await keys.Connected(spaceId, userId, SecretKind.SimliKey, cancellationToken));

    public async Task<string?> Save(Guid spaceId, Guid userId, string? apiKey, CancellationToken cancellationToken)
    {
        if (!keys.Available)
        {
            return AvatarKeys.Unavailable;
        }

        if (AvatarKeys.ReadKey(apiKey) is not { } key)
        {
            return "Paste a Simli API key.";
        }

        var (_, problem) = await provider.ReadFaces(key, cancellationToken);
        if (problem is null)
        {
            await keys.Save(spaceId, userId, SecretKind.SimliKey, key, cancellationToken);
        }

        return problem;
    }

    public async Task<SimliSettings> Disconnect(Guid spaceId, Guid userId, CancellationToken cancellationToken)
    {
        await keys.Disconnect(spaceId, userId, SecretKind.SimliKey, cancellationToken);
        return new(keys.Available, Connected: false);
    }

    public async Task<(IReadOnlyList<SimliFace> Faces, string? Problem)> Faces(
        Guid spaceId, Guid userId, CancellationToken cancellationToken)
    {
        if (!keys.Available)
        {
            return ([], AvatarKeys.Unavailable);
        }

        var key = await keys.Reveal(spaceId, userId, SecretKind.SimliKey, cancellationToken);
        return key is null
            ? ([], "Connect Simli in Voice settings to list your faces.")
            : await provider.ReadFaces(key, cancellationToken);
    }

    #endregion
}
