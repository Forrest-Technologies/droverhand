namespace Drover.Domain.Mail;

/// <summary>
/// A mailbox the server reads for the email that starts routines. One mailbox holds the messages for every routine on
/// the server, each addressed to its routine's own address; the server finds the routine from the address, so the
/// adapter never sees a space. An adapter reads at least once and may read a message again after a restart, which is
/// why the server keys each delivery by the message id.
/// </summary>
/// <remarks>
/// The server's sender rule trusts the <see cref="InboundMessage.From"/> the adapter supplies. An adapter must supply an
/// authenticated or envelope sender address, not one a message can set for display, and must set
/// <see cref="InboundMessage.ReceivedAt"/> to when the mailbox received the message. Tests with an in-memory adapter
/// cannot prove either; only a real adapter can.
/// </remarks>
public interface IInboundMail
{
    #region Properties

    /// <summary>The mailbox's own address, for the setup screen. Empty when the adapter has none to name.</summary>
    string Address { get; }

    #endregion

    #region Public Methods

    /// <summary>
    /// The messages that have arrived and not yet been acknowledged, oldest first, at most <paramref name="count"/> of
    /// them. A message the adapter cannot parse is counted and left out rather than stopping the read. A failure of the
    /// mailbox itself throws <see cref="InboundMailUnavailableException"/>; cancellation throws and is never reported as
    /// a failure.
    /// </summary>
    Task<IReadOnlyList<InboundMessage>> Read(int count, CancellationToken cancellationToken);

    /// <summary>
    /// Says the messages were handled, so they are not read again. A message read but not acknowledged, because the
    /// server stopped first, is read again and keys to the delivery it already logged.
    /// </summary>
    Task Acknowledge(IReadOnlyList<string> messageIds, CancellationToken cancellationToken);

    #endregion
}
