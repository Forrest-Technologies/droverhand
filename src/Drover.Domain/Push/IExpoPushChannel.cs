namespace Drover.Domain.Push;

/// <summary>
/// Delivers a generic wake-up to one Expo installation. The payload names no person, thread, server, or message: the
/// device wakes and asks the person's own server what to show. Distinct from <see cref="IPushChannel"/>, whose Web
/// Push payload is encrypted to the device and may carry the kind, thread, and person.
/// </summary>
public interface IExpoPushChannel
{
    /// <summary>The channel's name for logs and the status page.</summary>
    string Kind { get; }

    /// <summary>
    /// Sends the generic wake-up to <paramref name="token"/>. A token Expo will never deliver to answers
    /// <see cref="PushOutcome.SubscriptionGone"/>; a busy or unreachable service answers
    /// <see cref="PushOutcome.RetryLater"/>. Cancellation throws.
    /// </summary>
    Task<ExpoPushSendResult> Send(string token, CancellationToken cancellationToken);

    /// <summary>Reads delivery receipts for tickets Expo already accepted. Missing receipts are left pending.</summary>
    Task<IReadOnlyList<ExpoPushReceipt>> ReadReceipts(IReadOnlyList<string> ticketIds, CancellationToken cancellationToken);
}


/// <summary>The outcome of one Expo send, with the ticket id when Expo accepted the message.</summary>
public sealed record ExpoPushSendResult(PushOutcome Outcome, string? TicketId);


/// <summary>What Expo later said about one accepted ticket.</summary>
public sealed record ExpoPushReceipt(string TicketId, PushOutcome Outcome);
