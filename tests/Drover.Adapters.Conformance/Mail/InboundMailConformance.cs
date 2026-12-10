namespace Drover.Adapters.Conformance.Mail;

/// <summary>
/// What every <see cref="IInboundMail"/> must do. An adapter inherits this class and supplies a mailbox it can put
/// messages into. The suite holds the contract the server depends on: a message is handed over as it arrived, oldest
/// first, and keeps coming back until it is acknowledged, because the server keys each delivery by the message id and
/// an at-least-once mailbox therefore starts one run per message.
/// </summary>
public abstract class InboundMailConformance
{
    #region Properties

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Adapter Hooks

    /// <summary>A fresh mailbox, and the way to put a message into it as the mail service would.</summary>
    protected abstract (IInboundMail Mail, Action<InboundMessage> Deliver) CreateMailbox();

    #endregion

    #region Delivery

    [Fact]
    public void The_mailbox_names_itself()
    {
        var (mail, _) = CreateMailbox();

        mail.Address.Should().NotBeNull();
    }

    [Fact]
    public async Task An_empty_mailbox_hands_over_nothing()
    {
        var (mail, _) = CreateMailbox();

        (await mail.Read(10, Token)).Should().BeEmpty();
    }

    [Fact]
    public async Task What_arrived_is_handed_over_oldest_first()
    {
        var (mail, deliver) = CreateMailbox();
        deliver(Message("first"));
        deliver(Message("second"));
        deliver(Message("third"));

        var read = await mail.Read(10, Token);

        read.Select(message => message.MessageId).Should().Equal("first", "second", "third");
    }

    [Fact]
    public async Task A_read_takes_no_more_than_it_was_asked_for()
    {
        var (mail, deliver) = CreateMailbox();
        deliver(Message("first"));
        deliver(Message("second"));
        deliver(Message("third"));

        (await mail.Read(2, Token)).Select(message => message.MessageId).Should().Equal("first", "second");
    }

    #endregion

    #region Acknowledging

    [Fact]
    public async Task A_message_is_handed_over_again_until_it_is_acknowledged()
    {
        var (mail, deliver) = CreateMailbox();
        deliver(Message("one"));

        (await mail.Read(10, Token)).Should().ContainSingle();
        (await mail.Read(10, Token)).Should().ContainSingle("the first read did not say the message was handled");
    }

    [Fact]
    public async Task An_acknowledged_message_is_not_handed_over_again()
    {
        var (mail, deliver) = CreateMailbox();
        deliver(Message("one"));
        deliver(Message("two"));

        var first = await mail.Read(10, Token);
        await mail.Acknowledge([first[0].MessageId], Token);

        (await mail.Read(10, Token)).Select(message => message.MessageId).Should().Equal("two");
    }

    [Fact]
    public async Task A_message_with_no_id_is_handed_over_as_it_arrived()
    {
        var (mail, deliver) = CreateMailbox();
        deliver(Message(string.Empty));

        var read = (await mail.Read(10, Token)).Should().ContainSingle().Which;

        read.MessageId.Should().BeEmpty("the adapter does not invent an id; the server derives a key from the content");
    }

    [Fact]
    public async Task A_message_delivered_twice_is_handed_over_twice()
    {
        var (mail, deliver) = CreateMailbox();
        deliver(Message("repeated"));
        deliver(Message("repeated"));

        (await mail.Read(10, Token)).Select(message => message.MessageId).Should().Equal("repeated", "repeated");
    }

    #endregion

    #region What A Message Holds

    [Fact]
    public async Task A_message_keeps_its_sender_subject_bodies_and_attachments()
    {
        var (mail, deliver) = CreateMailbox();
        var sent = Message("whole") with
        {
            From = "sender@example.test",
            FromName = "A Sender",
            Subject = "An invoice",
            Text = "The plain body.",
            Html = "<p>The HTML body.</p>",
            Attachments = [new InboundAttachment("invoice.pdf", "application/pdf", new byte[] { 1, 2, 3 })],
        };
        deliver(sent);

        var read = (await mail.Read(10, Token)).Should().ContainSingle().Which;

        read.Should().Be(sent);
        read.SizeBytes.Should().Be(Encoding.UTF8.GetByteCount("The plain body.") + Encoding.UTF8.GetByteCount("<p>The HTML body.</p>") + 3);
    }

    #endregion

    #region Private Methods

    private static InboundMessage Message(string id) => new(
        id,
        "sender@example.test",
        null,
        "routine@mail.example.test",
        "A subject",
        "A body.",
        null,
        []);

    #endregion
}
