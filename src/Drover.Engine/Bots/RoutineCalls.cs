namespace Drover.Engine.Bots;

/// <summary>
/// A call from another system to a routine's address. The call carries an address key, a secret, and a body, and no
/// space or person, so the routine is found across spaces through <c>sys.find_call_routine</c>, which returns ids
/// only. Everything after that runs in the routine's own tenant scope as its owner (<see cref="ScheduleFiring.ReceiveCall"/>).
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item>Every refusal has the same status, body and headers, whether the secret was wrong, the address unknown, the
/// routine off, the bot paused, the body past the limit or the call past the rate. How long it takes differs by path. The secret is hashed and compared in constant
/// time on every path, against <see cref="UnmatchableHash"/> when there is nothing to compare it with.</item>
/// <item>The body was read by the caller before this is called, so no tenant scope is held while it arrives.</item>
/// <item>Header secrets are compared by hash. Signing secrets are revealed from the vault solely for verification.</item>
/// </list>
/// </remarks>
public sealed class RoutineCalls(RunScopes scopes, IOptions<DeploymentPolicyOptions> deployment, ILogger<RoutineCalls> logger)
{
    #region Constants

    /// <summary>The longest address key looked up. A key the server makes is 32 characters.</summary>
    public const int MaxKeyLength = 64;

    /// <summary>
    /// The most bytes of a call's body ever read, whatever the deployment's <c>MaxCallBodyBytes</c> says, so a server
    /// set to no limit still never holds an unbounded body in memory.
    /// </summary>
    public const int MaxBodyCeilingBytes = 16 * 1024 * 1024;

    #endregion

    #region Properties

    /// <summary>
    /// Compared with a presented secret's hash when there is no routine to compare it with, so the work done is the
    /// same. No secret hashes to it: it is not the hash of anything the server made.
    /// </summary>
    public static byte[] UnmatchableHash { get; } = new byte[SHA256.HashSizeInBytes];

    #endregion

    #region Public Methods

    /// <summary>True when a call was accepted, including verified repeats or filtered deliveries.</summary>
    public async Task<bool> Receive(
        string key, string? secret, CallBody body, CancellationToken cancellationToken, Func<string, string?>? header = null)
    {
        // A missing secret is hashed as empty text, which no made secret hashes to, so it is refused and counted like a wrong one.
        var presented = ScheduleService.HashCallSecret(secret ?? string.Empty);

        if (!deployment.Value.Rules.AllowCallRoutines || key.Length is 0 or > MaxKeyLength)
        {
            CryptographicOperations.FixedTimeEquals(presented, UnmatchableHash);
            return false;
        }

        var found = await scopes.WithoutTenant(
            services => services.GetRequiredService<BotScheduleRepository>().FindCallRoutine(key, cancellationToken),
            cancellationToken);

        if (found is null)
        {
            CryptographicOperations.FixedTimeEquals(presented, UnmatchableHash);
            return false;
        }

        var started = false;

        try
        {
            await scopes.For(found.SpaceId, found.OwnerUserId).InScope(async services =>
                started = await services.GetRequiredService<ScheduleFiring>().ReceiveCall(found.ScheduleId, presented, body, cancellationToken, header));
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            // A failure after the secret matched must not answer differently from a refusal. Only its kind is logged:
            // its text could hold the prompt or the body.
            logger.LogWarning("Receiving a call to routine {ScheduleId} failed: {Failure}", found.ScheduleId, failure.GetType().Name);
            return false;
        }

        return started;
    }

    #endregion
}
