namespace Drover.Native.Pages;

/// <summary>
/// The models offered by one connection. Keep the search and page in place while an admin checks a model's
/// settings. A provider can list thousands of models, but only one page is measured and drawn.
/// </summary>
internal sealed class ModelCatalogList : StackPanel
{
    #region Private Fields

    private readonly ModelCatalogWindow window = new();

    private readonly SearchBox search = new() { Label = "Search models" };

    private readonly IconButton earlier = new() { Icon = IconName.ChevronLeft, Label = "Previous models" };

    private readonly IconButton later = new() { Icon = IconName.ChevronRight, Label = "Next models" };

    private readonly TextBlock range = Styles.Text(null, "DvTextCaption");

    private readonly StackPanel rows = new();

    private readonly Grid pager = new() { ColumnSpacing = Tokens.Number("DvSpace2") };

    private Action<ModelCatalogResponse>? edit;

    private bool busy;

    #endregion

    #region Constructors

    public ModelCatalogList()
    {
        Spacing = Tokens.Number("DvSpace1");
        pager.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        pager.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        pager.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(range, 1);
        Grid.SetColumn(later, 2);
        range.VerticalAlignment = VerticalAlignment.Center;
        range.HorizontalAlignment = HorizontalAlignment.Center;
        AutomationProperties.SetLiveSetting(range, AutomationLiveSetting.Polite);
        pager.Children.Add(earlier);
        pager.Children.Add(range);
        pager.Children.Add(later);
        Children.Add(search);
        Children.Add(new ArrowKeyZone { Label = "Models", Items = rows });
        Children.Add(pager);
        search.ValueChanged += (_, _) =>
        {
            window.Find(search.Value);
            Draw();
        };
        earlier.Click += (_, _) => Move(window.Previous);
        later.Click += (_, _) => Move(window.Next);
    }

    #endregion

    #region Public Methods

    public void Show(IReadOnlyList<ModelCatalogResponse> entries, Action<ModelCatalogResponse>? open, bool pending)
    {
        edit = open;
        busy = pending;
        window.Show(entries);
        search.Shown(window.HasSearch || search.Value.Length > 0);
        Draw();
    }

    #endregion

    #region Private Methods

    private void Move(Func<bool> step)
    {
        if (step())
        {
            Draw();
            rows.StartBringIntoView(new() { AnimationDesired = false, VerticalAlignmentRatio = 0 });
        }
    }

    private void Draw()
    {
        rows.Children.Clear();
        if (window.Shown.Count == 0)
        {
            rows.Children.Add(PageParts.Waiting("No matching models. Try another name or ID."));
        }

        foreach (var entry in window.Shown)
        {
            rows.Children.Add(Row(entry));
        }

        range.Text = window.Range;
        earlier.IsEnabled = window.HasPrevious;
        later.IsEnabled = window.HasNext;
        pager.Shown(earlier.IsEnabled || later.IsEnabled);
    }

    private Border Row(ModelCatalogResponse entry)
    {
        var title = Styles.Text(entry.DisplayName);
        title.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        title.MaxLines = 2;
        title.TextTrimming = TextTrimming.CharacterEllipsis;
        ToolTipService.SetToolTip(title, entry.DisplayName);
        var names = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
        names.Children.Add(title);
        if (entry.DisplayName != entry.Model)
        {
            var id = BotParts.Mono(entry.Model);
            id.TextWrapping = TextWrapping.NoWrap;
            id.TextTrimming = TextTrimming.CharacterEllipsis;
            ToolTipService.SetToolTip(id, entry.Model);
            names.Children.Add(id);
        }

        var row = new Grid { MinHeight = Targets.Row, ColumnSpacing = Tokens.Number("DvSpace2") };
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.Children.Add(names);
        var facts = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
        if (entry.State != "available")
        {
            facts.Children.Add(new Badge
            {
                Text = entry.State is "missing" ? "Missing" : entry.State,
                Kind = BadgeKind.Warn,
                HorizontalAlignment = HorizontalAlignment.Right,
                Wraps = true,
            });
        }

        if (entry.Capabilities.Vision)
        {
            var reads = Styles.Text("Reads pictures", "DvTextCaption");
            reads.HorizontalAlignment = HorizontalAlignment.Right;
            facts.Children.Add(reads);
        }

        if (facts.Children.Count > 0)
        {
            row.ColumnDefinitions.Add(new() { Width = GridLength.Auto, MaxWidth = Tokens.Number("DvColumnMin") / 2 });
            Grid.SetColumn(facts, 1);
            row.Children.Add(facts);
        }

        if (edit is { } open)
        {
            var action = new IconButton
            {
                Icon = IconName.Edit,
                Label = $"Edit {entry.DisplayName}",
                VerticalAlignment = VerticalAlignment.Center,
                IsEnabled = !busy,
            };
            AutomationProperties.SetHelpText(action, entry.Model);
            action.Click += (_, _) => open(entry);
            ArrowKeyZone.SetIsItem(action, true);
            Grid.SetColumn(action, row.ColumnDefinitions.Count);
            row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            row.Children.Add(action);
        }

        var ruled = new Border
        {
            Child = row,
            BorderThickness = new(0, 0, 0, Tokens.Number("DvBorder")),
            Padding = Tokens.Space("DvSpace2", "DvSpace1"),
        };
        ruled.WhenShownOrRethemed(() => ruled.BorderBrush = Tokens.Brush(ruled, "DvLine"));
        return ruled;
    }

    #endregion
}
