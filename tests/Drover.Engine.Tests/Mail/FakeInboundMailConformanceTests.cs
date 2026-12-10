namespace Drover.Engine.Tests.Mail;

/// <summary>The in-memory mailbox the engine's tests use passes the same suite every inbound mail adapter will.</summary>
public sealed class FakeInboundMailConformanceTests : InboundMailConformance
{
    #region Adapter Hooks

    protected override (IInboundMail Mail, Action<InboundMessage> Deliver) CreateMailbox()
    {
        var mail = new FakeInboundMail();
        return (mail, mail.Deliver);
    }

    #endregion
}
