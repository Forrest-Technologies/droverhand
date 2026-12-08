namespace Drover.Testing;

/// <summary>
/// A mailbox in memory, for tests that need one without a mail server. A message put into it is handed over, oldest
/// first, until it is acknowledged. The same message can be put in twice, as a real mailbox may deliver it twice, and
/// the server keys both to one delivery. It is a test double, never part of the product.
/// </summary>
public sealed class FakeInboundMail : IInboundMail
{
    #region Private Fields

    private readonly Lock gate = new();

    private readonly List<InboundMessage> delivered = [];

    private readonly HashSet<string> acknowledged = [];

    #endregion

    #region Properties

    public string Address { get; set; } = "routines@mail.example.test";

    /// <summary>Set to make the next read and acknowledge fail as an unreachable mailbox does. Cleared when it is used.</summary>
    public Exception? Unavailable { get; set; }

    /// <summary>How many reads have been asked for, so a test can prove the loop asked at its own pace.</summary>
    public int Reads { get; private set; }

    #endregion

    #region Public Methods

    /// <summary>Puts a message into the mailbox, as the mail service would.</summary>
    public void Deliver(InboundMessage message)
    {
        lock (gate)
        {
            delivered.Add(message);
        }
    }

    public Task<IReadOnlyList<InboundMessage>> Read(int count, CancellationToken cancellationToken)
    {
        lock (gate)
        {
            Reads += 1;

            if (Unavailable is { } failure)
            {
                Unavailable = null;
                throw failure;
            }

            return Task.FromResult<IReadOnlyList<InboundMessage>>(
                [.. delivered.Where(message => !acknowledged.Contains(message.MessageId)).Take(count)]);
        }
    }

    public Task Acknowledge(IReadOnlyList<string> messageIds, CancellationToken cancellationToken)
    {
        lock (gate)
        {
            acknowledged.UnionWith(messageIds);
        }

        return Task.CompletedTask;
    }

    #endregion
}
