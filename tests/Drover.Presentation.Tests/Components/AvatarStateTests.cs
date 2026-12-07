namespace Drover.Presentation.Tests.Components;

public sealed class AvatarStateTests
{
    #region Public Methods

    [Fact]
    public void Each_expression_state_falls_back_to_its_run_state()
    {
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
