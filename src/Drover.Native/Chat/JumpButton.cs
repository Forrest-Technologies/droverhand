namespace Drover.Native.Chat;

/// <summary>One way back to the latest message, with a steady light only while the bot writes.</summary>
internal sealed class JumpButton : PlainButton
{
    #region Private Fields

    private readonly TextBlock caption = Styles.Text(MessageListViewModel.MoreBelowLabel, "DvTextCaption");

    private readonly LiveLight light = new()
    {
        Round = true,
        State = LiveState.Writing,
        Height = Tokens.Number("DvSpace2"),
        Width = Tokens.Number("DvSpace2"),
        HorizontalAlignment = HorizontalAlignment.Right,
        VerticalAlignment = VerticalAlignment.Top,
    };

    private string? shownName;

    #endregion

    #region Constructors

    public JumpButton()
    {
        Fill = "DvBg2";
        Ink = "DvText2";
        Radius = "DvRadiusFull";
        MinWidth = Height = Targets.Minimum;
        HorizontalAlignment = HorizontalAlignment.Center;
        VerticalAlignment = VerticalAlignment.Bottom;
        Margin = new(0, 0, 0, Tokens.Number("DvSpace3"));
        Visibility = Visibility.Collapsed;
        var arrow = new Grid();
        arrow.Children.Add(new Icon { NameOfIcon = IconName.ChevronDown, Size = 20 });
        arrow.Children.Add(light);
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace1") };
        caption.VerticalAlignment = VerticalAlignment.Center;
        row.Children.Add(caption);
        row.Children.Add(arrow);
        Content = row;
    }

    #endregion

    #region Public Methods

    public void Show(MessageListViewModel? model)
    {
        var name = model is { OffersJump: true } ? model.JumpName : null;
        if (shownName == name)
        {
            return;
        }

        shownName = name;
        if (name is null || model is null)
        {
            Visibility = Visibility.Collapsed;
            return;
        }

        var more = model.NewBelow && !model.WritingBelow;
        Padding = more ? Tokens.Space("DvSpace3", "DvSpace1") : new(0);
        caption.Visibility = more ? Visibility.Visible : Visibility.Collapsed;
        light.Visibility = model.WritingBelow ? Visibility.Visible : Visibility.Collapsed;
        Line = model.WritingBelow ? "DvIon" : "DvLine";
        AutomationProperties.SetName(this, name);
        ToolTipService.SetToolTip(this, name);
        Visibility = Visibility.Visible;
        Repaint();
    }

    #endregion

    #region Private Methods

    protected override void Painted() => caption.Foreground = CurrentInk;

    #endregion
}
