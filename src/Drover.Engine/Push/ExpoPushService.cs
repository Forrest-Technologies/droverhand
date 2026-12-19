namespace Drover.Engine.Push;

/// <summary>
/// Opt-in Expo registration for one person. Off unless the operator turned <c>AllowExpoPush</c> on. A registration
/// is bound to the signed-in person and an installation id; the token is stored and never returned.
/// </summary>
public sealed class ExpoPushService(
    ExpoPushRepository registrations,
    TenantScope scope,
    TenantContext tenant,
    TimeProvider time,
    IOptions<DeploymentPolicyOptions> policy)
{
    #region Constants

    public const int MaxInstallationsPerPerson = 10;

    #endregion

    #region Public Methods

    public bool IsAllowed => policy.Value.Rules.AllowExpoPush;

    /// <summary>Turns Expo wake-ups on for this installation of the signed-in person. False when the token is not one this server accepts.</summary>
    public async Task<bool> TurnOn(Guid userId, ExpoPushDeviceRequest device, CancellationToken cancellationToken)
    {
        if (!IsAllowed || device.InstallationId == Guid.Empty || !ExpoPushTokens.IsWellFormed(device.Token))
        {
            return false;
        }

        tenant.SetUser(userId);
        await using var work = await scope.Begin(cancellationToken);
        await registrations.ReleaseToken(device.Token, cancellationToken);
        var now = time.GetUtcNow();
        await registrations.Save(
            new ExpoPushRegistration
            {
                UserId = userId,
                InstallationId = device.InstallationId,
                Token = device.Token,
                CreatedAt = now,
                UpdatedAt = now,
            },
            MaxInstallationsPerPerson,
            cancellationToken);
        await work.Commit(cancellationToken);
        return true;
    }

    /// <summary>Stops waking this installation for the signed-in person. Another person's installation is left alone.</summary>
    public async Task TurnOff(Guid userId, Guid installationId, CancellationToken cancellationToken)
    {
        if (installationId == Guid.Empty)
        {
            return;
        }

        tenant.SetUser(userId);
        await using var work = await scope.Begin(cancellationToken);
        await registrations.Remove(installationId, cancellationToken);
        await work.Commit(cancellationToken);
    }

    #endregion
}
