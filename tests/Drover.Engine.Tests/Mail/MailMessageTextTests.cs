namespace Drover.Engine.Tests.Mail;

/// <summary>
/// Turning a raw message into what the server keeps: null characters removed, every display field bounded, every field
/// counted toward the size, a stable id for a message that has none, and the routine's secret redacted wherever the
/// message echoes it.
/// </summary>
public sealed class MailMessageTextTests
{
    #region Tests

    [Fact]
    public void A_message_with_no_id_gets_a_stable_key_from_its_own_content()
    {
        var raw = Raw("   ");

        MailMessageText.TryRead(raw, out var message, out _).Should().BeTrue();
        MailMessageText.TryRead(raw, out var again, out _).Should().BeTrue();

        message.MessageId.Should().NotBeNullOrWhiteSpace().And.Be(again.MessageId);
        message.MessageId.Should().Be(MailMessageText.Key(raw));
        MailMessageText.TryRead(raw with { Text = "different" }, out var other, out _).Should().BeTrue();
        other.MessageId.Should().NotBe(message.MessageId);
    }

    [Fact]
    public void An_id_longer_than_the_limit_is_replaced_by_its_hash()
    {
        var raw = Raw(new string('m', MailMessageText.MaxMessageIdLength + 1));

        MailMessageText.TryRead(raw, out var message, out _).Should().BeTrue();

        message.MessageId.Should().HaveLength(64);
        message.MessageId.Should().Be(MailMessageText.Key(raw));
    }

    [Fact]
    public void Null_characters_are_removed_from_every_text_field()
    {
        var raw = Raw("id\0one") with
        {
            From = "sender\0@example.test",
            FromName = "Sen\0der",
            Subject = "Sub\0ject",
            Text = "Bo\0dy",
            Attachments = [new InboundAttachment("in\0voice.txt", "text/plain", new byte[] { 1 })],
        };

        MailMessageText.TryRead(raw, out var message, out _).Should().BeTrue();

        message.MessageId.Should().Be("idone");
        message.From.Should().Be("sender@example.test");
        message.FromName.Should().Be("Sender");
        message.Subject.Should().Be("Subject");
        message.Text.Should().Be("Body");
        message.Attachments.Should().ContainSingle().Which.FileName.Should().Be("invoice.txt");
    }

    [Fact]
    public void Every_display_field_counts_toward_the_size()
    {
        var bare = Raw("id") with { From = "", FromName = null, Subject = "", Text = null, Attachments = [] };
        var full = bare with { From = "sender@example.test", FromName = "A Sender", Subject = "A subject", Text = "Body" };

        MailMessageText.TryRead(bare, out var small, out _).Should().BeTrue();
        MailMessageText.TryRead(full, out var large, out _).Should().BeTrue();

        large.SizeBytes.Should().BeGreaterThan(small.SizeBytes);
    }

    [Fact]
    public void Display_fields_are_bounded_and_the_sender_is_not_truncated_into_a_valid_one()
    {
        var raw = Raw("id") with
        {
            FromName = new string('n', 1_000),
            Subject = new string('s', 10_000),
            Attachments = [new InboundAttachment($"{new string('f', 1_000)}.txt", "text/plain", new byte[] { 1 })],
        };

        MailMessageText.TryRead(raw, out var message, out _).Should().BeTrue();

        message.FromName.Should().HaveLength(MailMessageText.MaxFromNameLength);
        message.Subject.Should().HaveLength(MailMessageText.MaxSubjectLength);
        message.Attachments.Single().FileName.Should().HaveLength(MailMessageText.MaxAttachmentNameLength);
        MailMessageText.TryRead(raw with { From = new string('a', MailMessageText.MaxFromLength + 1) }, out _, out var problem)
            .Should().BeFalse("an overlong sender cannot be kept as a sender");
        problem.Should().NotBeNull();
    }

    [Fact]
    public void The_body_is_the_plain_text_or_the_reduced_html()
    {
        MailMessageText.TryRead(Raw("id") with { Text = "<p>plain</p>" }, out var plain, out _).Should().BeTrue();
        MailMessageText.TryRead(Raw("id") with { Text = null, Html = "<p>First</p><p>Second</p>" }, out var html, out _).Should().BeTrue();

        plain.Text.Should().Be("<p>plain</p>");
        html.Text.Should().Be("First\nSecond");
    }

    [Fact]
    public void The_routine_secret_is_redacted_wherever_it_is_echoed()
    {
        var raw = Raw("id-localpart") with
        {
            From = "localpart@mail.example.test",
            FromName = "localpart",
            Subject = "Write to localpart@mail.example.test",
            Text = "The address is localpart and LOCALPART@mail.example.test.",
            Attachments = [new InboundAttachment("localpart.txt", "text/plain", new byte[] { 1 })],
        };
        MailMessageText.TryRead(raw, out var message, out _).Should().BeTrue();

        var redacted = message.Redact("localpart", "mail.example.test");

        redacted.MessageId.Should().Be("id-[redacted]");
        redacted.From.Should().Be("[redacted]");
        redacted.FromName.Should().Be("[redacted]");
        redacted.Subject.Should().Be("Write to [redacted]");
        redacted.Text.Should().Be("The address is [redacted] and [redacted].");
        redacted.Attachments.Single().FileName.Should().Be("[redacted].txt");
    }

    #endregion

    #region Private Methods

    private static InboundMessage Raw(string id) => new(
        id,
        "sender@example.test",
        "A Sender",
        "routine@mail.example.test",
        "A subject",
        "A body",
        null,
        [])
    {
        ReceivedAt = DateTimeOffset.Parse("2026-12-08T09:00:00Z", CultureInfo.InvariantCulture),
    };

    #endregion
}
