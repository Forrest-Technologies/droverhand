namespace Drover.Native.Layouts;

/// <summary>
/// Sign-in and setup: one narrow column on the yard, the wordmark above a faceted panel, one thing to do. What is
/// put in it is stacked in the panel.
/// </summary>
[Microsoft.UI.Xaml.Markup.ContentProperty(Name = nameof(Body))]
public sealed class EntryLayout : Grid
{
    #region Private Fields

    private readonly StackPanel column = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly Facet panel = new();

    private readonly StackPanel body = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly TextBlock word = Styles.Text("DroverHand", "DvTextH3");

    #endregion

    #region Constructors

    public EntryLayout()
    {
        word.CharacterSpacing = (int)Tokens.Dictionary["DvTracking"];
        word.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetHeadingLevel(word, AutomationHeadingLevel.None);
        var wordmark = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        wordmark.Children.Add(new DroverMark { VerticalAlignment = VerticalAlignment.Center });
        wordmark.Children.Add(word);

        panel.Children.Add(body);
        wordmark.Margin = new(Tokens.Number("DvSpace1"), 0, 0, 0);
        column.Children.Add(wordmark);
        column.Children.Add(panel);
        column.MaxWidth = Tokens.Number("DvDialogWidth");
        column.HorizontalAlignment = HorizontalAlignment.Stretch;

        Children.Add(new Yard());
        Children.Add(new ScrollViewer
        {
            Content = column,
            HorizontalScrollMode = ScrollMode.Disabled,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            IsTabStop = false,
        });
        SizeChanged += (_, _) => Fit();
        Fit();
    }

    #endregion

    #region Properties

    /// <summary>What the screen holds, stacked in the panel.</summary>
    public UIElementCollection Body => body.Children;

    #endregion

    #region Private Methods

    // Keep the first field in reach when the keyboard leaves only a short strip of the window.
    private void Fit()
    {
        var wide = ActualWidth >= (double)Styles.Dictionary["DvBreakEntry"];
        var side = Tokens.Number(wide ? "DvSpace4" : "DvSpace3");
        var top = wide && ActualHeight >= (double)Styles.Dictionary["DvBreakEntry"]
            ? Math.Min(ActualHeight / 10, 2 * Tokens.Number("DvSpace7")) : side;
        column.Padding = new(side, top, side, Tokens.Number("DvSpace5"));
        panel.Padding = wide ? new(Tokens.Number("DvSpace5")) : Tokens.Space("DvSpace3", "DvSpace4");
    }

    #endregion
}
