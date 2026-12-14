namespace Drover.Native.Chat;

/// <summary>Application chrome for the current model, run state, and usage of the last finished reply.</summary>
public sealed class ConversationStatus : Border
{
    #region Private Fields

    private const string EffortSeparator = " · ";

    private const string FallbackChip = "Model";

    private readonly Grid chrome = new();

    private readonly TextBlock current = Text();

    private readonly TextBlock modelWords = Text();

    private readonly TextBlock modelEffort = Text();

    private readonly TextBlock activity = Text();

    private readonly TextBlock took = Text();

    private readonly Icon expand = new()
    {
        NameOfIcon = IconName.ChevronDown,
        Size = (int)Tokens.Number("DvIcon16"),
        VerticalAlignment = VerticalAlignment.Center,
    };

    private readonly PlainButton modelButton = Segment();

    private readonly PlainButton usageButton = Segment();

    private readonly StackPanel figures = new() { Orientation = Orientation.Horizontal };

    private readonly TextBlock usageLabel = Text();

    private readonly UsagePopover popover = new();

    private ConversationStatusViewModel? model;

    private ComposerViewModel? composer;

    private string? liveStateLabel;

    private LiveWork? finishedRun;

    #endregion

    #region Constructors

    public ConversationStatus()
    {
        MinHeight = Targets.Minimum;
        BorderThickness = new(0, Tokens.Number("DvBorder"), 0, 0);
        AutomationProperties.SetAutomationId(this, "ConversationStatus");
        AutomationProperties.SetAutomationId(modelButton, "ConversationModel");

        chrome.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        chrome.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        chrome.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        chrome.ColumnDefinitions.Add(new() { Width = GridLength.Auto });

        // The name gives way first. The arrow stays with the words, even on a wide screen.
        var name = new Grid();
        name.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        name.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        name.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        modelEffort.Margin = new(Tokens.Number("DvSpace2"), 0, 0, 0);
        modelWords.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        Grid.SetColumn(modelEffort, 1);
        Grid.SetColumn(expand, 2);
        name.Children.Add(modelWords);
        name.Children.Add(modelEffort);
        expand.Margin = new(Tokens.Number("DvSpace1"), 0, 0, 0);
        name.Children.Add(expand);
        modelButton.Content = name;

        current.Margin = Tokens.Space("DvSpace3", "DvSpace1");
        activity.Margin = Tokens.Space("DvSpace2", "DvSpace1");
        took.Margin = Tokens.Space("DvSpace2", "DvSpace1");
        AutomationProperties.SetAutomationId(took, "ConversationRunTime");
        Grid.SetColumn(activity, 1);
        Grid.SetColumn(took, 2);
        Grid.SetColumn(usageButton, 3);
        usageButton.Padding = Tokens.Space("DvSpace2", "DvSpace1");
        usageButton.MinWidth = Targets.Minimum;
        usageLabel.Text = "Usage";
        chrome.Children.Add(current);
        chrome.Children.Add(modelButton);
        chrome.Children.Add(activity);
        chrome.Children.Add(took);
        chrome.Children.Add(usageButton);
        Child = chrome;

        modelButton.SizeChanged += (_, args) => modelEffort.MaxWidth = args.NewSize.Width / 3;
        chrome.SizeChanged += (_, _) => Fit();
        modelButton.Click += (_, _) =>
        {
            if (composer is { } shown)
            {
                Picker?.Open(modelButton, shown.Picker, ComposerViewModel.ModelLabel, FlyoutPlacementMode.TopEdgeAlignedLeft);
            }
        };
        usageButton.Click += async (_, _) => await popover.Open(usageButton);

        this.WhenShownOrRethemed(Show);
        Show();
    }

    #endregion

    #region Properties

    internal ModelPicker? Picker { get; init; }

    internal double ReadingWidth
    {
        set => chrome.MaxWidth = value;
    }

    internal string? LiveStateLabel
    {
        set
        {
            if (liveStateLabel != value)
            {
                liveStateLabel = value;
                Show();
            }
        }
    }

    /// <summary>The last run once it has ended. Its time stands here, so it takes no row above the composer.</summary>
    internal LiveWork? FinishedRun
    {
        set
        {
            if (finishedRun != value)
            {
                finishedRun = value;
                Show();
            }
        }
    }

    public ConversationStatusViewModel? Model
    {
        get => model;
        set
        {
            model?.PropertyChanged -= Changed;
            model = value;
            model?.PropertyChanged += Changed;
            Show();
        }
    }

    public ComposerViewModel? Composer
    {
        get => composer;
        set
        {
            composer?.PropertyChanged -= Changed;
            composer = value;
            composer?.PropertyChanged += Changed;
            Show();
        }
    }

    #endregion

    #region Private Methods

    private static TextBlock Text() => new()
    {
        FontFamily = Tokens.FontUi,
        FontSize = Tokens.Number("DvText12"),
        TextWrapping = TextWrapping.NoWrap,
        TextTrimming = TextTrimming.CharacterEllipsis,
        VerticalAlignment = VerticalAlignment.Center,
    };

    private static PlainButton Segment() => new()
    {
        Ink = "DvText2",
        Radius = null,
        RingInside = true,
        MinHeight = Targets.Minimum,
        Padding = Tokens.Space("DvSpace3", "DvSpace1"),
        HorizontalContentAlignment = HorizontalAlignment.Left,
        HorizontalAlignment = HorizontalAlignment.Stretch,
    };

    private void Changed(object? sender, System.ComponentModel.PropertyChangedEventArgs change)
    {
        if (DispatcherQueue.HasThreadAccess)
        {
            Show();
        }
        else
        {
            DispatcherQueue.TryEnqueue(Show);
        }
    }

    // The footer belongs to the pane, which can be narrow even on a desktop. Never let a long cost
    // or token count crowd out the model picker. The same button still names and opens all the figures.
    private void Fit()
    {
        if (chrome.ActualWidth <= 0)
        {
            return;
        }

        var third = chrome.ActualWidth / 3;
        activity.MaxWidth = took.MaxWidth = third;
        if (usageButton.Visibility is Visibility.Visible)
        {
            figures.Measure(new(double.PositiveInfinity, double.PositiveInfinity));
            var available = chrome.ActualWidth / 2;
            usageButton.MaxWidth = available;
            usageButton.Content = figures.DesiredSize.Width + usageButton.Padding.Left + usageButton.Padding.Right <= available
                ? figures : usageLabel;
        }
    }

    private void Show()
    {
        var parts = model?.Parts ?? [];
        var name = composer?.ActiveModelName ?? parts.FirstOrDefault(part => !part.IsNumber && !part.IsState)?.Text;
        var state = parts.FirstOrDefault(part => part.IsState)?.Text;
        if (state == liveStateLabel)
        {
            state = null;
        }

        var canPick = Picker is not null && composer is not null && ModelPicker.Offers(composer);
        var visible = model is { Enabled: true }
            && (state is not null || model.Usage is not null || name is not null || canPick || finishedRun is not null);

        Visibility = visible ? Visibility.Visible : Visibility.Collapsed;
        modelButton.Visibility = canPick ? Visibility.Visible : Visibility.Collapsed;
        current.Visibility = canPick ? Visibility.Collapsed : Visibility.Visible;
        current.Text = name is null ? string.Empty : Short(name);
        ToolTipService.SetToolTip(current, name);
        if (canPick)
        {
            ShowChip(composer!);
        }

        activity.Text = state ?? string.Empty;
        activity.Visibility = state is null ? Visibility.Collapsed : Visibility.Visible;
        ToolTipService.SetToolTip(activity, state);
        ShowTook();
        PaintFigures(parts.Where(part => part.IsNumber), visible ? model?.Usage : null);
        Fit();
        Background = Tokens.Brush(this, "DvBg1");
        BorderBrush = Tokens.Brush(this, "DvLine");
        current.Foreground = Tokens.Brush(this, "DvText2");
        activity.Foreground = Tokens.Brush(this, "DvIon");
    }

    // A finished run reads as its time alone when it completed, and as its state and time when it did not, so a failure is
    // never only a number. The accessible name says it in words.
    private void ShowTook()
    {
        var duration = finishedRun is { EndedAt: not null } run ? run.Elapsed(run.EndedAt.Value) : null;
        took.Visibility = duration is null ? Visibility.Collapsed : Visibility.Visible;
        if (duration is not { } time || finishedRun is not { } ended)
        {
            took.Text = string.Empty;
            return;
        }

        var clock = Words.Clock(time);
        var completed = string.Equals(ended.State, "completed", StringComparison.OrdinalIgnoreCase);
        took.Text = !completed && ended.State is { Length: > 0 } state
            ? $"{char.ToUpperInvariant(state[0])}{state[1..]} {clock}"
            : clock;
        var words = $"{ended.State ?? "Finished"}, took {Words.Duration(time)}";
        AutomationProperties.SetName(took, words);
        ToolTipService.SetToolTip(took, words);
        var failed = string.Equals(ended.State, "failed", StringComparison.OrdinalIgnoreCase);
        took.Foreground = Tokens.Brush(this, failed ? "DvDanger" : "DvText2");
    }

    // The picker separates model and effort with a dot. Here the name has more weight and the
    // optional effort has its own column. Both parts are spoken in full even when the name trims.
    private void ShowChip(ComposerViewModel shown)
    {
        var label = shown.ChipLabel.Length > 0 ? shown.ChipLabel : FallbackChip;
        var dot = label.LastIndexOf(EffortSeparator, StringComparison.Ordinal);
        var (words, effort) = dot > 0 ? (label[..dot], label[(dot + EffortSeparator.Length)..]) : (label, string.Empty);
        modelWords.Text = Short(words);
        modelEffort.Text = effort;
        modelEffort.Visibility = effort.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        modelButton.IsEnabled = !shown.ChoosingModel;

        AutomationProperties.SetName(
            modelButton,
            effort.Length == 0
                ? $"{ComposerViewModel.ModelLabel}: {words}"
                : $"{ComposerViewModel.ModelLabel}: {words}, reasoning effort {effort}");
        ToolTipService.SetToolTip(modelButton, label);
    }

    // A model named by a path (maker, then model) shows the model alone on this one line. The tooltip and the
    // accessible name keep the whole name, and so does the picker.
    private static string Short(string name)
    {
        var slash = name.LastIndexOf('/');
        return slash >= 0 && slash < name.Length - 1 ? name[(slash + 1)..] : name;
    }

    private void PaintFigures(IEnumerable<StatusPart> parts, ReplyUsageViewModel? usage)
    {
        popover.Model = usage;
        usageButton.Visibility = usage is null ? Visibility.Collapsed : Visibility.Visible;
        var words = parts.Select(part => part.Text).ToArray();
        AutomationProperties.SetName(usageButton, words.Length == 0
            ? ReplyUsageViewModel.Label
            : $"{ReplyUsageViewModel.Label}, {string.Join(", ", words)}");
        ToolTipService.SetToolTip(usageButton, ReplyUsageViewModel.Label);

        if (figures.Children.OfType<Border>().Select(part => (part.Child as TextBlock)?.Text)
            .SequenceEqual(words.Length == 0 ? ["Usage"] : words))
        {
            foreach (var rule in figures.Children.OfType<Border>())
            {
                rule.BorderBrush = Tokens.Brush(this, "DvLine");
                ((TextBlock)rule.Child).Foreground = Tokens.Brush(this, "DvText2");
            }

            return;
        }

        figures.Children.Clear();
        foreach (var word in words.Length == 0 ? ["Usage"] : words)
        {
            var label = Text();
            label.Text = word;
            label.Foreground = Tokens.Brush(this, "DvText2");
            figures.Children.Add(new Border
            {
                Child = label,
                VerticalAlignment = VerticalAlignment.Center,
                Padding = new(Tokens.Number("DvSpace1")),
                BorderBrush = Tokens.Brush(this, "DvLine"),
                BorderThickness = new(Tokens.Number("DvBorder"), 0, 0, 0),
            });
        }
    }

    #endregion
}
