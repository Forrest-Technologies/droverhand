namespace Drover.Native.Controls;

/// <summary>One short secondary action within a file or code block. The whole icon and label are the target.</summary>
internal sealed class InlineAction : PlainButton
{
    #region Private Fields

    private readonly TextBlock words = new() { TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center };

    private readonly Icon mark = new() { VerticalAlignment = VerticalAlignment.Center };

    #endregion

    #region Constructors

    public InlineAction(IconName icon, string label)
    {
        Padding = Tokens.Space("DvSpace2", "DvSpace1");
        MinWidth = Targets.Minimum;
        HorizontalAlignment = HorizontalAlignment.Left;
        VerticalAlignment = VerticalAlignment.Center;
        RingInside = true;
        Ink = "DvText2";
        FontSize = Tokens.Number("DvText13");
        FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace1") };
        content.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        Grid.SetColumn(words, 1);
        content.Children.Add(mark);
        content.Children.Add(words);
        Content = content;
        Icon = icon;
        Label = label;
    }

    #endregion

    #region Properties

    public IconName Icon
    {
        get => mark.NameOfIcon;
        set => mark.NameOfIcon = value;
    }

    public string Label
    {
        get => words.Text;
        set
        {
            words.Text = value;
            AutomationProperties.SetName(this, value);
        }
    }

    #endregion
}
