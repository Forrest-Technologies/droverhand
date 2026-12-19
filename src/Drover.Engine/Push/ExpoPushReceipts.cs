namespace Drover.Engine.Push;

/// <summary>
/// Reads Expo delivery receipts for tickets this server stored. A receipt that says the device is gone deletes that
/// person's registration. Tokens never enter this loop: the claim returns ids, and a gone device is removed in the
/// person's own tenant scope.
/// </summary>
public sealed class ExpoPushReceipts(
    IExpoPushChannel channel,
    RunScopes scopes,
    TimeProvider time,
    IOptions<DeploymentPolicyOptions> policy,
    ILogger<ExpoPushReceipts> logger)
{
    #region Constants

    public const int MaxTicketsPerPass = 50;

    #endregion

    #region Public Methods

    public async Task<int> Check(CancellationToken cancellationToken)
    {
        if (!policy.Value.Rules.AllowExpoPush)
        {
            return 0;
        }

        var now = time.GetUtcNow();
        var due = await scopes.WithoutTenant(
            services => services.GetRequiredService<ExpoPushRepository>()
                .ClaimDueReceipts(now, now.AddMinutes(5), MaxTicketsPerPass, cancellationToken),
            cancellationToken);
        if (due.Count == 0)
        {
            return 0;
        }

        var receipts = await channel.ReadReceipts([.. due.Select(row => row.TicketId)], cancellationToken);
        var byTicket = receipts.ToDictionary(receipt => receipt.TicketId, StringComparer.Ordinal);
        var handled = 0;

        foreach (var row in due)
        {
            if (!byTicket.TryGetValue(row.TicketId, out var receipt))
            {
                continue;
            }

            await Apply(row, receipt.Outcome, cancellationToken);
            handled++;
        }

        if (handled > 0)
        {
            logger.LogInformation("Read {Count} Expo push receipts", handled);
        }

        return handled;
    }

    #endregion

    #region Private Methods

    private Task Apply(DueExpoPushReceipt row, PushOutcome outcome, CancellationToken cancellationToken) =>
        scopes.ForUser(row.UserId).Transact(
            async services =>
            {
                var registrations = services.GetRequiredService<ExpoPushRepository>();
                if (outcome is PushOutcome.SubscriptionGone)
                {
                    await registrations.RemoveIds([row.RegistrationId], cancellationToken);
                    return;
                }

                if (outcome is PushOutcome.Delivered)
                {
                    await registrations.ClearTicket(row.RegistrationId, cancellationToken);
                }
            },
            cancellationToken);

    #endregion
}
