namespace Drover.Native.Chat;

/// <summary>
/// The sections of the picker as a way to jump among them: a column of tiles beside the list on a wide window, a row
/// of chips above it on a phone. The section in view is filled and says so to assistive technology. A connection's
/// tile shows a two letter monogram of its name in the theme's frame, Favorites shows the star, and Recent models has
/// none. It scrolls on its own when what it holds does not fit.
/// </summary>
internal sealed class ModelPickerRail : ScrollViewer
{
    #region Private Fields

    private readonly bool tiles;

    private readonly StackPanel strip;

    private readonly Action<string> jump;

    #endregion

    #region Constructors

    /// <param name="tiles">True for the column of tiles, false for the row of chips.</param>
    /// <param name="jump">Called with the key of the section a press chose.</param>
    public ModelPickerRail(bool tiles, Action<string> jump)
    {
        this.tiles = tiles;
        this.jump = jump;
        strip = new() { Orientation = tiles ? Orientation.Vertical : Orientation.Horizontal, Spacing = Tokens.Number("DvSpace1") };
        var zone = new ArrowKeyZone { Label = tiles ? "Sections" : "Sections of the list", Items = strip };
        IsTabStop = false;
        Content = zone;
        if (tiles)
        {
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
            HorizontalScrollMode = ScrollMode.Disabled;
            VerticalScrollMode = ScrollMode.Auto;
            Padding = new(Tokens.Number("DvSpace2"));
        }
        else
        {
            HorizontalScrollBarVisibility = ScrollBarVisibility.Hidden;
            VerticalScrollBarVisibility = ScrollBarVisibility.Disabled;
            HorizontalScrollMode = ScrollMode.Auto;
            VerticalScrollMode = ScrollMode.Disabled;

#if !ANDROID && !__IOS__
            // The row of chips scrolls sideways, and a wheel with no sideways turn would otherwise do nothing over it.
            // A touch screen has no wheel, and the platform does not report one.
            PointerWheelChanged += (_, wheel) => ScrollSideways(wheel);
#endif
        }
    }

    #endregion

    #region Public Methods

    /// <summary>The first two letters of the first two words of a name, or the first two letters of a name of one word.</summary>
    public static string Monogram(string name)
    {
        var words = name.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries);
        var letters = words.Length switch
        {
            0 => string.Empty,
            1 => words[0][..Math.Min(2, words[0].Length)],
            _ => $"{words[0][0]}{words[1][0]}",
        };

        return letters.ToUpperInvariant();
    }

    /// <summary>Brings the tiles or chips in step with the sections, leaving the one that has the focus where it is.</summary>
    public void Show(IReadOnlyList<ModelPickerSection> sections)
    {
        Keyed.Sync(
            strip,
            [.. sections.Where(section => section.Kind is not ModelPickerSectionKind.Recent)],
            section => section.Key,
            Create,
            Update);

        // A chip that is the one in view is kept in sight, as the list moves under it.
        if (!tiles && strip.Children.OfType<FacetLink>().FirstOrDefault(link => link.IsCurrent) is { } current)
        {
            current.StartBringIntoView(new() { AnimationDesired = false });
        }
    }

    #endregion

    #region Private Methods

#if !ANDROID && !__IOS__
    private void ScrollSideways(PointerRoutedEventArgs wheel)
    {
        var turn = wheel.GetCurrentPoint(this).Properties;
        var step = turn.IsHorizontalMouseWheel ? turn.MouseWheelDelta : -turn.MouseWheelDelta;
        ChangeView(Math.Clamp(HorizontalOffset + step, 0, ScrollableWidth), null, null, disableAnimation: true);
        wheel.Handled = true;
    }
#endif

    private FacetLink Create(ModelPickerSection section)
    {
        var link = new FacetLink
        {
            Edge = "DvLine",
            HoverEdge = "DvLine",
            HorizontalAlignment = tiles ? HorizontalAlignment.Center : HorizontalAlignment.Left,
            Padding = tiles ? new(0) : Tokens.Space("DvSpace2", "DvSpace1"),
            MinHeight = Targets.Minimum,
        };
        if (tiles)
        {
            link.Width = Targets.Minimum;
        }

        ArrowKeyZone.SetIsItem(link, true);
        link.Click += (_, _) =>
        {
            if (link.Tag is string key)
            {
                jump(key);
            }
        };
        return link;
    }

    private void Update(FacetLink link, ModelPickerSection section)
    {
        var unavailable = section.Kind is ModelPickerSectionKind.Unavailable;
        link.Ink = unavailable ? "DvText3" : "DvText2";
        link.ShowCurrent(section.InView, "In view");
        link.Refresh();
        link.Content = Face(link.Content, section);

        var name = section.Kind is ModelPickerSectionKind.Favorites ? "Favorites" : section.Name;
        AutomationProperties.SetName(link, unavailable ? $"Go to {name}, not available" : $"Go to {name}");
        // A tile is a monogram or a star, so its name is a tooltip. A chip says its name.
        if (tiles)
        {
            ToolTipService.SetToolTip(link, name);
        }
    }

    // What the tile or chip shows: the star, a monogram, or the name.
    private object Face(object? shown, ModelPickerSection section)
    {
        if (section.Kind is ModelPickerSectionKind.Favorites && tiles)
        {
            return shown is Icon { NameOfIcon: IconName.Star } ? shown : new Icon { NameOfIcon = IconName.Star, Size = (int)Tokens.Number("DvIcon16") };
        }

        var words = tiles ? Monogram(section.Name) : section.Name;
        if (shown is TextBlock text && text.Text == words)
        {
            return text;
        }

        return new TextBlock
        {
            Text = words,
            FontFamily = Tokens.FontUi,
            FontSize = Tokens.Number("DvText12"),
            FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"],
            TextWrapping = TextWrapping.NoWrap,
            TextTrimming = TextTrimming.CharacterEllipsis,
            MaxWidth = Tokens.Number("DvMenuWidth"),
            VerticalAlignment = VerticalAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Center,
        };
    }

    #endregion
}
