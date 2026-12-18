namespace Drover.Presentation.Tests.Components;

public sealed class AvatarStateTests
{
    #region Public Methods

    [Fact]
    public void A_call_distinguishes_listening_from_talking_even_with_a_picture()
    {
        BotLookState.CharacterName("Scout", AvatarState.Listening).Should().Be("Scout, listening");
        BotLookState.PictureName("Scout", AvatarState.Talking).Should().Be("Scout's picture, talking");
        BotLookState.RingToken(AvatarState.Listening).Should().BeNull();
        BotLookState.RingToken(AvatarState.Talking).Should().Be("DvIon");
    }

    [Fact]
    public void Each_expression_state_falls_back_to_its_run_state()
    {
        AvatarState.Listening.SheetState().Should().Be(AvatarState.Rest);
        AvatarState.Talking.SheetState().Should().Be(AvatarState.Writing);
        AvatarState.Yes.SheetState().Should().Be(AvatarState.Rest);
        AvatarState.No.SheetState().Should().Be(AvatarState.Rest);
        AvatarState.Excited.SheetState().Should().Be(AvatarState.Rest);
        AvatarState.Curious.SheetState().Should().Be(AvatarState.Rest);
        AvatarState.Sorry.SheetState().Should().Be(AvatarState.Rest);
        AvatarState.Thinking.SheetState().Should().Be(AvatarState.Thinking);
    }

    #endregion
}
