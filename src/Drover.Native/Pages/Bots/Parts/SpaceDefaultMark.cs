namespace Drover.Native.Pages;

/// <summary>
/// The line at the top of a bot editor section that says whether its setting is the space's default or the bot's own,
/// with one action to go back to the default. Hidden where the space sets no default to compare with.
/// </summary>
public sealed class SpaceDefaultMark : Grid
{
    #region Private Fields

    private readonly Badge badge = new();

    private readonly Button useDefault = new() { Content = BotDefaultChoices.UseDefaultLabel, Padding = Tokens.Space("DvSpace2", "DvSpace1") };

    #endregion

    #region Constructors

    public SpaceDefaultMark(BotEditorViewModel editor, string setting)
    {
        AutomationProperties.SetAutomationId(this, $"SpaceDefault-{setting}");
        AutomationProperties.SetName(useDefault, $"{BotDefaultChoices.UseDefaultLabel}: {BotDefaultChoices.Title(setting).ToLowerInvariant()}");
        AutomationProperties.SetAutomationId(useDefault, $"UseSpaceDefault-{setting}");
        useDefault.Click += async (_, _) => await editor.UseSpaceDefault(setting);
        var row = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
        row.Children.Add(badge);
        row.Children.Add(useDefault);
        Children.Add(row);
    }

    #endregion

    #region Public Methods

    /// <summary>Shows the mark for the setting's state: the space's default, the bot's own, or no default to show.</summary>
    public void Show(bool? follows)
    {
        this.Shown(follows is not null);
        badge.Text = follows is true ? BotDefaultChoices.FollowsLabel : BotDefaultChoices.OwnLabel;
        useDefault.Shown(follows is false);
    }

    #endregion
}
