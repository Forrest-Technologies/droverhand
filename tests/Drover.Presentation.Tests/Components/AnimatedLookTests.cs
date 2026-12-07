namespace Drover.Presentation.Tests.Components;

public sealed class AnimatedLookTests
{
    #region Private Fields

    private static readonly SpriteSheetBody sheet = new(
        64,
        64,
        new Dictionary<string, IReadOnlyList<SpriteFrameBody>>
        {
            [BotLookStates.Rest] = [new(0, 500), new(1, 500)],
            [BotLookStates.Thinking] = [new(2, 200), new(3, 200)],
            [BotLookStates.Writing] = [new(4, 100), new(5, 100)],
            [BotLookStates.Tool] = [new(6, 160), new(7, 160)],
            [BotLookStates.Waiting] = [new(8, 400), new(9, 400)],
            [BotLookStates.Idle] = [new(10, 100), new(11, 100)],
            [BotLookStates.Failed] = [new(12, 300), new(13, 300)],
            [BotLookStates.Talking] = [new(14, 120), new(15, 120)],
            [BotLookStates.Yes] = [new(16, 160), new(17, 160)],
            [BotLookStates.No] = [new(18, 160), new(19, 160)],
            [BotLookStates.Excited] = [new(20, 120), new(21, 120)],
            [BotLookStates.Curious] = [new(22, 300), new(23, 300)],
            [BotLookStates.Sorry] = [new(24, 300), new(25, 300)],
        });

    #endregion

    #region Public Methods

    [Fact]
    public void Each_state_plays_its_own_loop()
    {
        var player = new SpriteSheetPlayer(sheet);

        player.Show(AvatarState.Thinking, reducedMotion: false, size: 96);
        player.Current!.Value.Showing.Should().Be(2);
        player.Advance(TimeSpan.FromMilliseconds(200)).Should().BeTrue();
        player.Current!.Value.Showing.Should().Be(3);
        player.Advance(TimeSpan.FromMilliseconds(200)).Should().BeTrue();
        player.Current!.Value.Showing.Should().Be(2, "each state loops its own keys");

        player.Show(AvatarState.Writing, reducedMotion: false, size: 96);
        player.Advance(TimeSpan.FromMilliseconds(SpriteSheetPlayer.ArrivalMilliseconds));
        player.Current!.Value.Showing.Should().Be(4);
        player.Advance(TimeSpan.FromMilliseconds(100)).Should().BeTrue();
        player.Current!.Value.Showing.Should().Be(5);
        player.Advance(TimeSpan.FromMilliseconds(100)).Should().BeTrue();
        player.Current!.Value.Showing.Should().Be(4);
    }

    [Fact]
    public void A_pose_becomes_the_next_instead_of_replacing_it()
    {
        var player = new SpriteSheetPlayer(sheet);
        player.Show(AvatarState.Thinking, reducedMotion: false, size: 96);

        player.Advance(TimeSpan.FromMilliseconds(50));
        var early = player.Current!.Value;
        player.Advance(TimeSpan.FromMilliseconds(50));
        var half = player.Current!.Value;
        player.Advance(TimeSpan.FromMilliseconds(50));
        var late = player.Current!.Value;

        (early.Frame, early.NextFrame).Should().Be((2, 3), "both poses are drawn while one becomes the other");
        early.Mix.Should().BeInRange(0.01f, 0.24f, "the change gathers speed");
        half.Mix.Should().BeApproximately(0.5f, 0.001f);
        late.Mix.Should().BeInRange(0.76f, 0.99f, "and settles");
    }

    [Fact]
    public void The_head_travels_between_keys_and_never_jumps()
    {
        var player = new SpriteSheetPlayer(Moving(BotLookStates.Thinking, new(0, 400), new(0, 400, X: 0.04f, Y: -0.02f, Turn: 4, Zoom: 1.04f)));
        player.Show(AvatarState.Thinking, reducedMotion: false, size: 96);

        var last = player.Current!.Value;
        var furthest = 0f;
        for (var step = 0; step < 100; step++)
        {
            player.Advance(TimeSpan.FromMilliseconds(16)).Should().BeTrue("a moving head changes on every tick");
            var now = player.Current!.Value;
            Math.Abs(now.X - last.X).Should().BeLessThan(0.004f, "the head moves a little each tick");
            Math.Abs(now.Turn - last.Turn).Should().BeLessThan(0.4f);
            now.Mix.Should().Be(0, "one pose held through a move is drawn once");
            furthest = Math.Max(furthest, now.X);
            last = now;
        }

        furthest.Should().BeApproximately(0.04f, 0.001f, "the head reaches each key");
    }

    [Fact]
    public void A_new_state_starts_from_where_the_head_is()
    {
        var player = new SpriteSheetPlayer(Moving(BotLookStates.Thinking, new(0, 400), new(1, 400, X: 0.04f, Turn: 4)));
        player.Show(AvatarState.Thinking, reducedMotion: false, size: 96);
        player.Advance(TimeSpan.FromMilliseconds(400));
        var before = player.Current!.Value;

        player.Show(AvatarState.Writing, reducedMotion: false, size: 96);

        var after = player.Current!.Value;
        (after.Showing, after.X, after.Turn).Should().Be((before.Showing, before.X, before.Turn));
        player.Moves.Should().BeTrue("it moves into the new state");
        player.Advance(TimeSpan.FromMilliseconds(SpriteSheetPlayer.ArrivalMilliseconds / 2));
        player.Current!.Value.X.Should().BeInRange(0.001f, 0.039f);
        player.Advance(TimeSpan.FromMilliseconds(SpriteSheetPlayer.ArrivalMilliseconds / 2));
        (player.Current!.Value.Showing, player.Current!.Value.X).Should().Be((0, 0f));
    }

    [Fact]
    public void Coming_to_rest_moves_there_and_then_stops()
    {
        var player = new SpriteSheetPlayer(Moving(BotLookStates.Thinking, new(1, 400, X: 0.04f), new(1, 400)));
        player.Show(AvatarState.Thinking, reducedMotion: false, size: 96);

        player.Show(AvatarState.Rest, reducedMotion: false, size: 96);

        player.Moves.Should().BeTrue();
        player.Advance(TimeSpan.FromMilliseconds(SpriteSheetPlayer.ArrivalMilliseconds)).Should().BeTrue();
        player.Moves.Should().BeFalse("nothing moves while nothing happens");
        player.Advance(TimeSpan.FromSeconds(5)).Should().BeFalse();
    }

    [Fact]
    public void A_sheet_written_before_keys_could_move_plays_at_its_own_size()
    {
        var old = JsonSerializer.Deserialize<SpriteSheetBody>(
            """{"frameWidth":64,"frameHeight":64,"states":{"Rest":[{"frame":0,"milliseconds":500}],"Thinking":[{"frame":1,"milliseconds":200},{"frame":2,"milliseconds":200}]}}""",
            JsonSerializerOptions.Web)!;
        var player = new SpriteSheetPlayer(old);

        player.Show(AvatarState.Thinking, reducedMotion: false, size: 96);
        player.Advance(TimeSpan.FromMilliseconds(100));

        var now = player.Current!.Value;
        (now.X, now.Y, now.Turn, now.Zoom).Should().Be((0f, 0f, 0f, 1f));
        (now.Frame, now.NextFrame).Should().Be((1, 2));
    }

    [Fact]
    public void Reduced_motion_shows_one_still_frame_per_state()
    {
        var player = new SpriteSheetPlayer(sheet);

        foreach (var state in Enum.GetValues<AvatarState>())
        {
            player.Show(state, reducedMotion: true, size: 96);

            player.Moves.Should().BeFalse();
            player.Advance(TimeSpan.FromSeconds(5)).Should().BeFalse();
            player.Current.Should().NotBeNull();
            player.Current!.Value.Mix.Should().Be(0);
        }

        player.Show(AvatarState.Failed, reducedMotion: true, size: 96);
        player.Current!.Value.Showing.Should().Be(13, "a state that plays once is shown as it ends");
    }

    [Theory]
    [InlineData(AvatarState.Idle, 10, 11)]
    [InlineData(AvatarState.Failed, 12, 13)]
    public void A_state_that_ends_plays_once_then_holds_a_still_frame(AvatarState state, int first, int last)
    {
        var player = new SpriteSheetPlayer(sheet);

        player.Show(state, reducedMotion: false, size: 96);
        player.Current!.Value.Showing.Should().Be(first);
        player.Advance(TimeSpan.FromMilliseconds(300)).Should().BeTrue();
        player.Current!.Value.Showing.Should().Be(last);
        player.Advance(TimeSpan.FromMilliseconds(300)).Should().BeFalse();
        player.Current!.Value.Showing.Should().Be(last, "it holds its last key");
        player.Moves.Should().BeFalse();
    }

    [Fact]
    public void Below_24_px_one_still_frame_is_shown()
    {
        var player = new SpriteSheetPlayer(sheet);

        player.Show(AvatarState.Thinking, reducedMotion: false, size: 20);

        player.Moves.Should().BeFalse();
        player.Advance(TimeSpan.FromSeconds(1)).Should().BeFalse();
        player.Current!.Value.Showing.Should().Be(2);

        player.Show(AvatarState.Thinking, reducedMotion: false, size: 24);
        player.Moves.Should().BeTrue("24 px and larger play the loop");
    }

    #endregion

    #region Private Methods

    private static SpriteSheetBody Moving(string state, params SpriteFrameBody[] keys) =>
        new(
            64,
            64,
            new Dictionary<string, IReadOnlyList<SpriteFrameBody>>
            {
                [BotLookStates.Rest] = [new(0, 500)],
                [BotLookStates.Writing] = [new(0, 300), new(0, 300, X: -0.01f)],
                [state] = keys,
            });

    #endregion
}
