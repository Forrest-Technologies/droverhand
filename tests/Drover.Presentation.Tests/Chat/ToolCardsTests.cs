namespace Drover.Presentation.Tests.Chat;

public sealed class ToolCardsTests
{
    [Fact]
    public void Phone_status_and_transcript_tool_cards_use_plain_words()
    {
        var status = new ToolCallView(
            Guid.CreateVersion7(),
            "phone.status",
            "phone.status",
            """{"call_id":"status-call"}""",
            "allow",
            "running");
        var checkedStatus = status with { State = "completed" };
        var transcript = new ToolCallView(
            Guid.CreateVersion7(),
            "phone_transcript",
            "phone_transcript",
            """{"call_id":"transcript-call"}""",
            "allow",
            "running");
        var readTranscript = transcript with { State = "completed" };

        status.ToCard().Label.Should().Be("Checking a phone call");
        checkedStatus.ToCard().Label.Should().Be("Checked a phone call");
        transcript.ToCard().Label.Should().Be("Reading a call transcript");
        readTranscript.ToCard().Label.Should().Be("Read a call transcript");
        (status with { State = "awaiting_approval" }).ToCard().Request.Should().Be("check a phone call");
        (transcript with { State = "awaiting_approval" }).ToCard().Request.Should().Be("read a call transcript");
    }

    [Fact]
    public void Phone_call_tool_card_uses_plain_words_and_shows_number_summary()
    {
        var arguments =
            """
            {
              "phone_number": "+15555550100",
              "task": "Confirm Tuesday at ten, and ask whether another time is better.",
              "first_sentence": "Hello, I am calling to confirm your appointment.",
              "voice": "warm",
              "max_duration_minutes": 5
            }
            """;
        var call = new ToolCallView(
            Guid.CreateVersion7(),
            "phone.call",
            "phone.call",
            arguments,
            "ask",
            "awaiting_approval",
            Details:
            [
                new("max_duration_minutes", "5 minutes"),
                new("provider", "Fake phone"),
            ]);

        var card = call.ToCard();

        card.Label.Should().Be("Place a phone call");
        card.Request.Should().Be("place a phone call");
        card.Summary.Should().Be("+15555550100");
        card.Facts.Select(fact => (fact.Name, fact.Value)).Should().Equal(
            ("Number", "+15555550100"),
            ("Task", "Confirm Tuesday at ten, and ask whether another time is better."),
            ("First sentence", "Hello, I am calling to confirm your appointment."),
            ("Voice", "warm"),
            ("Duration", "5 minutes"),
            ("Provider", "Fake phone"));
    }
}
