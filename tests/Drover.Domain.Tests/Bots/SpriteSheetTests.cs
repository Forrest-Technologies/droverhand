namespace Drover.Domain.Tests.Bots;

public sealed class SpriteSheetTests
{
    #region Public Methods

    [Fact]
    public void A_description_with_a_missing_state_is_refused_with_the_state_named()
    {
        var sheet = Sheet(states: Running(except: BotLookStates.Waiting));

        var check = SpriteSheetRules.Validate(sheet, 256, 128, 24, 512);

        check.Sheet.Should().BeNull();
        check.Refusal.Should().Contain(BotLookStates.Waiting);
    }

    [Fact]
    public void A_frame_outside_the_image_is_refused()
    {
        var states = Running();
        states[BotLookStates.Thinking] = [new SpriteFrame(8, 200)];
        var sheet = Sheet(states: states);

        var check = SpriteSheetRules.Validate(sheet, 256, 128, 24, 512);

        check.Sheet.Should().BeNull();
        check.Refusal.Should().Contain("outside the image");
    }

    [Fact]
    public void A_frame_time_under_40_ms_is_refused()
    {
        var states = Running();
        states[BotLookStates.Thinking] = [new SpriteFrame(1, 39)];
        var sheet = Sheet(states: states);

        var check = SpriteSheetRules.Validate(sheet, 256, 128, 24, 512);

        check.Sheet.Should().BeNull();
        check.Refusal.Should().Contain("40 ms");
    }

    [Theory]
    [InlineData(0.3f, 0f, 0f, 1f)]
    [InlineData(0f, -0.3f, 0f, 1f)]
    [InlineData(0f, 0f, 25f, 1f)]
    [InlineData(0f, 0f, 0f, 1.5f)]
    [InlineData(0f, 0f, 0f, 0.5f)]
    [InlineData(float.NaN, 0f, 0f, 1f)]
    public void A_key_that_moves_the_character_out_of_its_frame_is_refused(float x, float y, float turn, float zoom)
    {
        var states = Running();
        states[BotLookStates.Thinking] = [new SpriteFrame(1, 200, x, y, turn, zoom)];

        var check = SpriteSheetRules.Validate(Sheet(states: states), 256, 128, 24, 512);

        check.Sheet.Should().BeNull();
        check.Refusal.Should().Contain("out of its frame");
    }

    [Fact]
    public void A_key_keeps_where_it_puts_the_character_and_a_zoom_left_out_is_the_pose_at_its_own_size()
    {
        var states = Running();
        states[BotLookStates.Thinking] =
        [
            new SpriteFrame(1, 200, 0.02f, -0.01f, 3, 1.02f),
            new SpriteFrame(1, 200) with { Zoom = 0 },
        ];

        var kept = SpriteSheetRules.Validate(Sheet(states: states), 256, 128, 24, 512).Sheet!;

        kept.FramesFor(BotLookStates.Thinking).Should().Equal(
            new SpriteFrame(1, 200, 0.02f, -0.01f, 3, 1.02f),
            new SpriteFrame(1, 200));
    }

    [Fact]
    public void Expression_state_missing_from_a_sheet_falls_back_to_its_run_state()
    {
        var check = SpriteSheetRules.Validate(Sheet(), 256, 128, 24, 512);
        var sheet = check.Sheet!;

        sheet.FramesFor(BotLookStates.Talking).Should().BeSameAs(sheet.FramesFor(BotLookStates.Writing));
        sheet.FramesFor(BotLookStates.Yes).Should().BeSameAs(sheet.FramesFor(BotLookStates.Rest));
        sheet.FramesFor(BotLookStates.Curious).Should().BeSameAs(sheet.FramesFor(BotLookStates.Rest));
        sheet.FramesFor(BotLookStates.Thinking).Should().NotBeSameAs(sheet.FramesFor(BotLookStates.Rest));
    }

    [Fact]
    public void A_sheet_over_the_frame_limit_is_refused_with_the_rule_named()
    {
        var states = Running();
        states[BotLookStates.Thinking] = [new SpriteFrame(0, 200), new SpriteFrame(1, 200)];
        var sheet = Sheet(states: states);

        var check = SpriteSheetRules.Validate(sheet, 256, 128, 1, 512);

        check.Sheet.Should().BeNull();
        check.Refusal.Should().Contain("MaxLookFramesPerState");
    }

    [Fact]
    public void A_sheet_over_the_frame_edge_is_refused_with_the_rule_named()
    {
        var check = SpriteSheetRules.Validate(Sheet(), 256, 128, 24, 32);

        check.Sheet.Should().BeNull();
        check.Refusal.Should().Contain("MaxLookFrameEdgePixels");
    }

    #endregion

    #region Private Methods

    private static SpriteSheet Sheet(
        int frameWidth = 64,
        int frameHeight = 64,
        Dictionary<string, IReadOnlyList<SpriteFrame>>? states = null) =>
        new()
        {
            FrameWidth = frameWidth,
            FrameHeight = frameHeight,
            States = states ?? Running(),
        };

    private static Dictionary<string, IReadOnlyList<SpriteFrame>> Running(string? except = null)
    {
        Dictionary<string, IReadOnlyList<SpriteFrame>> states = [];
        var index = 0;
        foreach (var state in new[] { BotLookStates.Rest, BotLookStates.Thinking, BotLookStates.Writing, BotLookStates.Tool, BotLookStates.Waiting, BotLookStates.Idle, BotLookStates.Failed })
        {
            if (state != except)
            {
                states[state] = [new SpriteFrame(index, 200)];
            }

            index++;
        }

        return states;
    }

    #endregion
}
