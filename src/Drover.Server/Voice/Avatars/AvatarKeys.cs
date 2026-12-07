namespace Drover.Server.Voice.Avatars;

/// <summary>Stores one encrypted key per provider and space.</summary>
internal sealed class AvatarKeys(RunScopes scopes, IOptions<DeploymentPolicyOptions> policy)
{
    #region Constants

    public const string Unavailable = "Live avatars are disabled on this server.";

    #endregion

    #region Properties

    public bool Available => policy.Value.Rules.AllowLiveAvatars;

    #endregion

    #region Public Methods

    public Task<bool> Connected(Guid spaceId, Guid userId, SecretKind kind, CancellationToken cancellationToken) =>
        scopes.For(spaceId, userId).Transact(
            async services => await services.GetRequiredService<SecretRepository>()
                .FindAvatarKey(kind, cancellationToken) is not null,
            cancellationToken);

    public static string? ReadKey(string? apiKey) =>
        apiKey?.Trim() is { Length: > 0 and <= FieldLimits.AvatarApiKey } key
            && key.All(character => character is >= '!' and <= '~') ? key : null;

    public Task Save(Guid spaceId, Guid userId, SecretKind kind, string key, CancellationToken cancellationToken) =>
        scopes.For(spaceId, userId).Transact(async services =>
        {
            var secrets = services.GetRequiredService<SecretRepository>();
            var vault = services.GetRequiredService<ISecretVault>();
            await secrets.LockAvatarKey(kind, cancellationToken);
            var existing = await secrets.FindAvatarKey(kind, cancellationToken);
            if (existing is { } id)
            {
                await vault.Replace(id, key, cancellationToken);
            }
            else
            {
                await vault.Store(kind, key, privateToUserId: null, cancellationToken);
            }

            Audit(services, spaceId, userId, kind, existing is null ? "connected" : "key_replaced");
        }, cancellationToken);

    public Task Disconnect(Guid spaceId, Guid userId, SecretKind kind, CancellationToken cancellationToken) =>
        scopes.For(spaceId, userId).Transact(async services =>
        {
            var secrets = services.GetRequiredService<SecretRepository>();
            await secrets.LockAvatarKey(kind, cancellationToken);
            if (await secrets.FindAvatarKey(kind, cancellationToken) is { } id)
            {
                await services.GetRequiredService<ISecretVault>().Delete(id, cancellationToken);
                Audit(services, spaceId, userId, kind, "disconnected");
            }
        }, cancellationToken);

    public Task<string?> Reveal(Guid spaceId, Guid userId, SecretKind kind, CancellationToken cancellationToken) =>
        scopes.For(spaceId, userId).Transact(async services =>
        {
            var secrets = services.GetRequiredService<SecretRepository>();
            await secrets.LockAvatarKey(kind, cancellationToken);
            return await secrets.FindAvatarKey(kind, cancellationToken) is { } id
                ? await services.GetRequiredService<ISecretVault>().Reveal(id, cancellationToken)
                : null;
        }, cancellationToken);

    #endregion

    #region Private Methods

    private static void Audit(IServiceProvider services, Guid spaceId, Guid userId, SecretKind kind, string action)
    {
        var provider = kind is SecretKind.SimliKey ? "simli" : "talking_avatar";
        services.GetRequiredService<AuditLog>().Record(
            AuditActor.Person(userId), $"{provider}.{action}", AuditTargets.Space, spaceId, null, null);
    }

    #endregion
}
