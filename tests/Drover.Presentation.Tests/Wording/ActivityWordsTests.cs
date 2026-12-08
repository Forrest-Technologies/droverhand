namespace Drover.Presentation.Tests.Wording;

/// <summary>The Activity screen's sentences. Each one is the wording the screen shows for that fact.</summary>
public sealed class ActivityWordsTests
{
    #region Tests

    [Fact]
    public void Every_outcome_is_a_word_and_a_failure_names_its_cause()
    {
        ActivityWords.Outcome("completed").Should().Be("Finished");
        ActivityWords.Outcome("cancelled").Should().Be("Cancelled");
        ActivityWords.Outcome("waiting").Should().Be("Waiting");
        ActivityWords.Outcome("running").Should().Be("Working");
        ActivityWords.Outcome("queued").Should().Be("Working");
        ActivityWords.Outcome("failed").Should().Be("Failed");
        ActivityWords.Outcome("failed", "The model did not answer.").Should().Be("Failed: The model did not answer.");
        ActivityWords.Outcome("failed", "The model stopped").Should().Be("Failed: The model stopped.");
        ActivityWords.Outcome("failed", "   ").Should().Be("Failed", "a blank cause is no cause");
        ActivityWords.Outcome("teleported").Should().Be("Working", "an outcome this build does not know is still working");
    }

    [Fact]
    public void Every_start_reason_is_said_in_words()
    {
        ActivityWords.Started("message").Should().Be("You asked");
        ActivityWords.Started("schedule", "Every weekday at 08:00").Should().Be("Routine: Every weekday at 08:00");
        ActivityWords.Started("schedule").Should().Be("A routine");
        ActivityWords.Started("call").Should().Be("Called from outside");
        ActivityWords.Started("delegation", handedBy: "Scout").Should().Be("Scout handed it over");
        ActivityWords.Started("delegation").Should().Be("A bot handed it over");
        ActivityWords.Started("initiative").Should().Be("On its own");
        ActivityWords.Started("teleported").Should().Be("Started another way", "a start this build does not know is not guessed at");
    }

    [Fact]
    public void A_row_says_its_line_and_how_long_it_took()
    {
        var started = ActivityWords.Started("schedule", "Every weekday at 08:00");

        ActivityWords.Line("Lead", started, "Write the brief.\nKeep it short.")
            .Should().Be("Lead. Routine: Every weekday at 08:00: Write the brief.");
        ActivityWords.Timing("Mon 5 Jan, 08:00", TimeSpan.FromSeconds(48))
            .Should().Be("Mon 5 Jan, 08:00, took 48 seconds");
        ActivityWords.Timing("Mon 5 Jan, 08:00", null).Should().Be("Mon 5 Jan, 08:00");
        ActivityWords.RunName("Finished", "Lead. You asked: Write the brief.")
            .Should().Be("Finished, Lead. You asked: Write the brief.");
    }

    [Fact]
    public void Show_new_runs_names_the_count()
    {
        ActivityWords.NewRuns(1).Should().Be("Show 1 new run");
        ActivityWords.NewRuns(3).Should().Be("Show 3 new runs");
    }

    [Fact]
    public void A_bulk_confirmation_names_the_count_and_the_result_names_a_call_decided_elsewhere()
    {
        ActivityWords.Confirm(true, 2).Should().Be("Approve 2 calls?");
        ActivityWords.Confirm(false, 1).Should().Be("Deny 1 call?");
        ActivityWords.BulkResult(true, 2, [new ActivityElsewhere(false, "Pat")])
            .Should().Be("2 approved. 1 was already denied by Pat.");
        ActivityWords.BulkResult(false, 2, [new ActivityElsewhere(false, "Pat"), new ActivityElsewhere(false, "Pat")])
            .Should().Be("2 denied. 2 were already denied by Pat.");
        ActivityWords.BulkResult(true, 1, [], 2).Should().Be("1 approved. 2 were not sent.");
        ActivityWords.BulkResult(false, 0, [], 1).Should().Be("1 was not sent.");
        ActivityWords.Approval("Sample bot", "run a command").Should().Be("Sample bot asks to run a command");
        ActivityWords.Takeover("Sample bot").Should().Be("Sample bot asks you to take over its screen");
        ActivityWords.Secret("Sample bot").Should().Be("Sample bot asks you to type a value on the screen");
        ActivityWords.Select("Sample bot asks to run a command")
            .Should().Be("Select: Sample bot asks to run a command");
    }

    #endregion
}
