namespace Drover.Native.Pages;

/// <summary>
/// The time zone of a routine. Its job: let a person choose one by name without knowing how it is spelled. A button
/// says the zone chosen with its offset, and opens a sheet to search the server's list, the device's own zone first.
/// When the list cannot be loaded the zone is typed instead, and the control says so.
/// </summary>
internal sealed class TimeZoneControl : StackPanel
{
    #region Private Fields

    private readonly RoutinesSectionViewModel part;

    private readonly StackPanel choice = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly FacetLink trigger = new()
    {
        Role = AutomationControlType.Button,
        Fill = "DvBg0",
        HoverFill = "DvBg0",
        Edge = "DvEdge",
        HoverEdge = "DvText2",
        Ink = "DvText",
        Padding = Tokens.Space("DvSpace3", "DvSpace1"),
    };

    private readonly TextBlock zone = new()
    {
        FontFamily = Tokens.FontUi,
        FontSize = Tokens.Number("DvText14"),
        TextTrimming = TextTrimming.CharacterEllipsis,
        TextWrapping = TextWrapping.NoWrap,
        VerticalAlignment = VerticalAlignment.Center,
    };

    private readonly StackPanel typing = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly Field typed = new() { Label = RoutineWhenFields.TimeZoneLabel, Hint = RoutineWhenFields.TimeZoneHint };

    private readonly TextBlock failed = BotParts.Hint(RoutineWhenFields.TimeZonesFailed);

    private readonly Sheet sheet;

    private readonly SearchBox search = new() { Label = RoutineWhenFields.ZoneSearchLabel };

    private readonly TextBlock loading = BotParts.Hint(RoutineWhenFields.TimeZonesLoading);

    private readonly TextBlock none = BotParts.Hint(RoutineWhenFields.NoTimeZone);

    private readonly TextBlock deviceHeading = Styles.Text(RoutineWhenFields.ThisDevice, "DvTextLabel");

    private readonly StackPanel deviceRows = new();

    private readonly TextBlock othersHeading = Styles.Text(RoutineWhenFields.AllTimeZones, "DvTextLabel");

    private readonly StackPanel rows = new();

    private readonly ArrowKeyZone keys = new() { Label = RoutineWhenFields.TimeZoneLabel };

    private readonly Button earlier = new() { Content = RoutineWhenFields.EarlierTimeZones, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };

    private readonly Button later = new() { Content = RoutineWhenFields.MoreTimeZones, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };

    // A list of every zone the server knows is over four hundred names, so a page of it is drawn and the rest is a step away.
    private readonly ListWindow<TimeZoneChoice> window = new(choice => choice.Id) { Page = 40, Most = 40, Step = 20 };

    private string? searched;

    private bool showing;

    #endregion

    #region Constructors

    public TimeZoneControl(RoutinesSectionViewModel part)
    {
        this.part = part;
        Spacing = Tokens.Number("DvSpace1");

        var expand = new Icon { NameOfIcon = IconName.ChevronDown, VerticalAlignment = VerticalAlignment.Center };
        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        content.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(expand, 1);
        content.Children.Add(zone);
        content.Children.Add(expand);
        trigger.Content = content;
        trigger.Click += (_, _) => part.OpenZonePicker();
        choice.Children.Add(BotParts.ChoiceLabel(RoutineWhenFields.TimeZoneLabel));
        choice.Children.Add(trigger);

        typed.OnChanged(() => showing, text => _ = part.ChooseTimeZone(text));
        typing.Children.Add(failed);
        typing.Children.Add(typed);

        earlier.Click += (_, _) =>
        {
            window.ShowEarlier();
            Draw();
        };
        later.Click += (_, _) =>
        {
            window.ShowLater();
            Draw();
        };
        search.ValueChanged += (_, _) =>
        {
            if (!showing)
            {
                part.SearchZones(search.Value);
            }
        };
        keys.MovesVertically = true;
        keys.Items = BotParts.Column(null, earlier, rows, later);

        sheet = new Sheet
        {
            Title = RoutineWhenFields.ChooseZoneTitle,
            InitialFocus = search,
            Body = PageParts.SheetBody(search, loading, none, BotParts.Column("DvSpace1", deviceHeading, deviceRows), BotParts.Column("DvSpace1", othersHeading, keys)),
        };
        sheet.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!showing && !sheet.Open)
            {
                part.SetZonePickerOpen(false);
            }
        });

        Children.Add(choice);
        Children.Add(typing);
        Children.Add(sheet);
    }

    #endregion

    #region Public Methods

    public void Show()
    {
        showing = true;
        var choosing = !part.TimeZonesFailed;
        choice.Shown(choosing);
        typing.Shown(!choosing);
        zone.Show(part.ZoneButton);
        AutomationProperties.SetName(trigger, $"{RoutineWhenFields.TimeZoneLabel}, {part.ZoneButton}");
        trigger.Refresh();
        typed.Show(part.TimeZone);
        ShowSheet();
        showing = false;
    }

    #endregion

    #region Private Methods

    private void ShowSheet()
    {
        sheet.Open = part.ZonePickerOpen && !part.TimeZonesFailed;

        if (!sheet.Open)
        {
            return;
        }

        var waiting = part.TimeZones is null;
        loading.Shown(waiting);
        var device = part.DeviceZone;
        var others = part.OtherZones;
        none.Shown(!waiting && device is null && others.Count == 0);
        deviceHeading.Shown(device is not null);
        deviceRows.Shown(device is not null);
        othersHeading.Shown(others.Count > 0);
        keys.Shown(others.Count > 0);
        search.Value = part.ZoneQuery;

        // A new search starts from the top of what it found; the same list keeps its place.
        var fresh = searched != part.ZoneQuery;
        searched = part.ZoneQuery;
        TimeZoneChoice[] onDevice = device is null ? [] : [device];
        Keyed.Sync(deviceRows, onDevice, found => found.Id, Row, Mark);

        if (fresh)
        {
            window.Show([]);
        }

        window.Show(others);

        if (fresh && others.Count > 0)
        {
            window.Reach(others[0].Id);
        }

        Draw();
    }

    private void Draw()
    {
        earlier.Shown(window.Earlier > 0);
        later.Shown(window.Later > 0);
        Keyed.Sync(rows, window.Shown, found => found.Id, Row, Mark);
    }

    private ChoiceRow Row(TimeZoneChoice found)
    {
        var row = new ChoiceRow(TimeZoneWords.Label(found), false);
        row.Chosen += () => _ = part.ChooseTimeZone(found.Id);
        return row;
    }

    private void Mark(ChoiceRow row, TimeZoneChoice found) => row.Selected = found.Id == part.TimeZone;

    #endregion
}
