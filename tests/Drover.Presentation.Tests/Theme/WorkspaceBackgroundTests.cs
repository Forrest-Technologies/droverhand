namespace Drover.Presentation.Tests.Theme;

public sealed class WorkspaceBackgroundTests
{
    #region Public Methods

    [Theory]
    [InlineData(WorkspaceBackground.Theme, YardTexture.Lines, false)]
    [InlineData(WorkspaceBackground.Plain, YardTexture.None, false)]
    [InlineData(WorkspaceBackground.Dots, YardTexture.Dots, false)]
    [InlineData(WorkspaceBackground.Lines, YardTexture.Lines, false)]
    [InlineData(WorkspaceBackground.Grid, YardTexture.Grid, false)]
    [InlineData(WorkspaceBackground.SoftDots, YardTexture.Dots, true)]
    [InlineData(WorkspaceBackground.SoftGrid, YardTexture.Grid, true)]
    public void Only_opted_in_backgrounds_move_and_reduced_motion_keeps_the_texture(
        WorkspaceBackground choice, YardTexture texture, bool moves)
    {
        choice.Texture(YardTexture.Lines).Should().Be(texture);
        choice.Animates(reducedMotion: false).Should().Be(moves);
        choice.Animates(reducedMotion: true).Should().BeFalse();
    }

    [Theory]
    [InlineData("5")]
    [InlineData("SoftGrid,SoftGrid")]
    [InlineData("unknown")]
    [InlineData("")]
    public void Invalid_settings_cannot_enable_motion(string stored)
    {
        var device = new MemorySettings();
        device.Write(ThemeModel.BackgroundKey, stored);
        var model = new ThemeModel(device, NullLogger<ThemeModel>.Instance);
        model.Load();
        model.Background.Should().Be(WorkspaceBackground.Theme);
    }

    [Fact]
    public void Background_survives_reload_and_an_account_change_without_altering_the_account_theme()
    {
        var device = new MemorySettings();
        var model = new ThemeModel(device, NullLogger<ThemeModel>.Instance);
        model.Load();
        model.Background.Should().Be(WorkspaceBackground.Theme);
        model.Background = WorkspaceBackground.SoftGrid;
        device.Values.Should().NotContainKey(ThemeModel.SettingName);

        var restarted = new ThemeModel(device, NullLogger<ThemeModel>.Instance);
        restarted.Load();
        restarted.ApplyFromServer(new("night-yard", "light"));
        restarted.Background.Should().Be(WorkspaceBackground.SoftGrid);
        restarted.Background = WorkspaceBackground.Theme;
        restarted.Background.Texture(restarted.Theme.Surfaces.Texture).Should().Be(YardTexture.Dots);
    }

    [Fact]
    public void Storage_failure_keeps_the_choice_for_the_session()
    {
        var model = new ThemeModel(new MemorySettings { Refuses = true }, NullLogger<ThemeModel>.Instance);
        model.Load();
        model.Background = WorkspaceBackground.Grid;
        model.Background.Should().Be(WorkspaceBackground.Grid);
    }

    #endregion
}
