namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// The live edge of a conversation: one tick of the trail for each real step of the turn the run writes, the state in
/// words for the ticker, and what the live edge mark shows. At rest there is nothing, so nothing moves.
/// </summary>
public sealed class LiveWorkTests
{
    #region Private Fields

    private static readonly ChatMessage asked = new("person", FromPerson: true, "Find me a flight.");

    #endregion

    #region Public Methods

    [Theory]
    [InlineData("trail-ticker", false, "Thinking")]
    [InlineData("ticker", false, "Thinking")]
    [InlineData("trail", false, null)]
    [InlineData("edge", false, null)]
    [InlineData("edge", true, "Waiting for you")]
    [InlineData("all", true, "Waiting for you")]
    public void Identifies_the_state_already_readable_in_the_live_strip(string style, bool waiting, string? label)
    {
        var work = LiveWork.Of(new([asked], Working: true, Thinking: !waiting, Waiting: waiting));

        work.DisplayedState(LivenessStyle.Of(style)).Should().Be(label);
        LiveWork.Rest.DisplayedState(LivenessStyle.Of(style)).Should().BeNull();
    }

    [Theory]
    [InlineData("completed")]
    [InlineData("failed")]
    [InlineData("cancelled")]
    public void A_run_clock_counts_up_then_freezes_at_its_recorded_end(string status)
    {
        var start = DateTimeOffset.UnixEpoch;
        var run = RunView.Start(Guid.Empty) with { StartedAt = start, Status = "running" };
        var live = LiveWork.Of(new([asked], Working: true), run);

        live.Elapsed(start.AddSeconds(9)).Should().Be(TimeSpan.FromSeconds(9));

        var finished = LiveWork.Of(new([asked]), run with { Status = status, FinishedAt = start.AddSeconds(10) });
        finished.Shown.Should().BeTrue();
        finished.State.Should().Be(status);
        finished.Elapsed(start.AddHours(1)).Should().Be(TimeSpan.FromSeconds(10));
        finished.Edge.Should().Be(LiveEdge.None);
    }

    [Fact]
    public void A_newer_finished_run_from_another_device_takes_over_the_duration()
    {
        var start = DateTimeOffset.UnixEpoch;
        var older = RunView.Start(Guid.Empty) with
        {
            StartedAt = start,
            FinishedAt = start.AddSeconds(4),
            Status = "completed",
        };
        var newer = new ThreadRunTiming(Guid.CreateVersion7(), "failed", start.AddSeconds(5), start.AddSeconds(12));

        var work = LiveWork.Of(new([asked]), older, newer);

        work.State.Should().Be("failed");
        work.Elapsed(start.AddHours(1)).Should().Be(TimeSpan.FromSeconds(7));
    }

    [Fact]
    public void A_run_that_never_started_has_no_running_time()
    {
        var now = DateTimeOffset.UnixEpoch;
        var queued = RunView.Start(Guid.Empty);
        var cancelled = queued with { Status = "cancelled", FinishedAt = now.AddSeconds(2) };

        LiveWork.Of(new([asked], Working: true), queued).Elapsed(now).Should().Be(TimeSpan.Zero);
        LiveWork.Of(new([asked]), cancelled).Elapsed(now.AddHours(1)).Should().Be(TimeSpan.Zero);
    }

    [Fact]
    public void At_rest_nothing_shows()
    {
        var work = LiveWork.Of(new([asked, new("reply", false, "Done.")]));

        work.Should().Be(LiveWork.Rest);
        work.Shown.Should().BeFalse();
        work.AccessibleName.Should().BeEmpty();
    }

    [Fact]
    public void Before_its_first_step_the_run_shows_one_live_thinking_tick()
    {
        var work = LiveWork.Of(new([asked], Working: true, Thinking: true));

        work.Trail.Should().Equal(new TrailMark(TrailStep.Thinking, TrailOutcome.Live));
        work.Edge.Should().Be(LiveEdge.Thinking);
        work.State.Should().Be(TurnLedger.Thinking);
        work.AccessibleName.Should().Be($"{TurnLedger.Thinking}, 1 step so far");
    }

    [Fact]
    public void A_running_tool_is_a_live_tool_tick_and_the_edge_names_it()
    {
        var reply = new ChatMessage("reply", false, string.Empty) { Reasoning = "Looking it up.", Tools = [Tool(ToolPhase.Running)] };

        var work = LiveWork.Of(new([asked, reply], Working: true));

        work.Trail.Should().Equal(
            new TrailMark(TrailStep.Thinking, TrailOutcome.Done),
            new TrailMark(TrailStep.Tool, TrailOutcome.Live));
        work.Edge.Should().Be(LiveEdge.Tool);
        work.Tool.Should().Be("web.search", "the chip names the tool, where the ticker says what it does");
        work.State.Should().Be("Searching the web");
    }

    [Fact]
    public void A_finished_tool_keeps_how_it_ended_and_words_arriving_are_the_live_tick()
    {
        var first = new ChatMessage("first", false, string.Empty) { Tools = [Tool(ToolPhase.Done), Tool(ToolPhase.Failed)] };
        var writing = new ChatMessage("writing", false, "Three flights match.", Streaming: true);

        var work = LiveWork.Of(new([asked, first, writing], Working: true));

        work.Trail.Should().Equal(
            new TrailMark(TrailStep.Tool, TrailOutcome.Ok),
            new TrailMark(TrailStep.Tool, TrailOutcome.Failed),
            new TrailMark(TrailStep.Writing, TrailOutcome.Live));
        work.Edge.Should().Be(LiveEdge.Writing);
        work.Tool.Should().BeNull();
    }

    [Fact]
    public void Only_the_turn_after_the_last_thing_a_person_said_lays_ticks()
    {
        var earlier = new ChatMessage("earlier", false, "An earlier answer.") { Tools = [Tool(ToolPhase.Done)] };

        var work = LiveWork.Of(new([earlier, asked], Working: true, Thinking: true));

        work.Steps.Should().Be(1);
    }

    [Fact]
    public void A_run_waiting_for_a_person_says_so()
    {
        var reply = new ChatMessage("reply", false, string.Empty) { Tools = [Tool(ToolPhase.WaitingForYou)] };

        var work = LiveWork.Of(new([asked, reply], Working: true, Waiting: true));

        work.Edge.Should().Be(LiveEdge.Waiting);
        work.State.Should().Be(ConversationStatusViewModel.WaitingForYou);
        work.Trail.Should().Equal(new TrailMark(TrailStep.Tool, TrailOutcome.Live));
    }

    [Fact]
    public void A_long_run_draws_its_newest_ticks_and_counts_the_rest()
    {
        var reply = new ChatMessage("reply", false, string.Empty)
        {
            Tools = [.. Enumerable.Range(0, LiveWork.MostMarks + 6).Select(_ => Tool(ToolPhase.Done)), Tool(ToolPhase.Running)],
        };

        var work = LiveWork.Of(new([asked, reply], Working: true));

        work.Trail.Should().HaveCount(LiveWork.MostMarks);
        work.Earlier.Should().Be(7);
        work.Trail[^1].Should().Be(new TrailMark(TrailStep.Tool, TrailOutcome.Live));
        work.AccessibleName.Should().EndWith($"{LiveWork.MostMarks + 7} steps so far");
    }

    #endregion

    #region Private Methods

    private static ToolCard Tool(ToolPhase phase) =>
        new(Guid.CreateVersion7(), phase, "Searching the web", "search the web", "flights", "{}", true, null, null, []) { Tool = "web.search" };

    #endregion
}
