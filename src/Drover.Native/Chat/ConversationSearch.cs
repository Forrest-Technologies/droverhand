namespace Drover.Native.Chat;

/// <summary>
/// The search box above the crew, and what it found in its place: each message a link that opens its conversation
/// scrolled to it. Enter searches, Escape clears, and the arrow keys move among the results. While nothing is
/// searched for, the crew shows as it always does.
/// </summary>
public sealed class ConversationSearch : StackPanel
{
    #region Private Fields

    private readonly ConversationSearchViewModel model;

    private readonly SearchBox field = new() { Label = ConversationSearchViewModel.Label };

    private readonly IconButton submit = new()
    {
        Icon = IconName.ChevronRight,
        Label = ConversationSearchViewModel.Placeholder,
    };

    private readonly IconButton clear = new()
    {
        Icon = IconName.Close,
        Label = ConversationSearchViewModel.ClearAction,
        VerticalAlignment = VerticalAlignment.Bottom,
    };

    private readonly Switch mineOnly = new()
    {
        Label = ConversationSearchViewModel.MineOnlyLabel,
        About = ConversationSearchViewModel.MineOnlyHint,
    };

    private readonly TextBlock status = Styles.Text(null, "DvTextCaption");

    private readonly EmptyState failed = new()
    {
        Title = ConversationSearchViewModel.FailedTitle,
        Cause = ConversationSearchViewModel.FailedTitle,
        ActionLabel = ConversationSearchViewModel.TryAgain,
    };

    private readonly EmptyState nothing = new()
    {
        Cause = ConversationSearchViewModel.NothingCause,
        ActionLabel = ConversationSearchViewModel.ClearAction,
    };

    private readonly Button older = new() { Content = ConversationSearchViewModel.OlderAction, HorizontalAlignment = HorizontalAlignment.Left };

    private readonly StackPanel list = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly ArrowKeyZone results = new() { Label = "Messages found" };

    #endregion

    #region Constructors

    public ConversationSearch()
        : this(Pieces.Make<ConversationSearchViewModel>())
    {
    }

    /// <summary>A search with a view model made elsewhere, for the gallery, which reads from a sample server.</summary>
    internal ConversationSearch(ConversationSearchViewModel model)
    {
        this.model = model;
        Spacing = Tokens.Number("DvSpace1");
        Padding = new(0, 0, 0, Tokens.Number("DvSpace1"));
        if (Targets.IsCoarse)
        {
            // Both actions share one slot. Dismissing the keyboard on touch-down can move it before the tap lands.
            submit.AllowFocusOnInteraction = false;
            clear.AllowFocusOnInteraction = false;
        }

        var box = new Grid { ColumnSpacing = Tokens.Number("DvSpace1") };
        box.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        box.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(clear, 1);
        Grid.SetColumn(submit, 1);
        box.Children.Add(field);
        box.Children.Add(clear);
        box.Children.Add(submit);

        results.Items = list;
        Pieces.SayWhenShown(status);
        Children.Add(box);
        Children.Add(mineOnly);
        Children.Add(status);
        Children.Add(failed);
        Children.Add(nothing);
        Children.Add(results);
        Children.Add(older);

        field.ValueChanged += (_, _) =>
        {
            model.Query = field.Value;
            ShowSearchActions();
        };
        field.PreviewKeyDown += async (_, key) =>
        {
            if (key.Key is VirtualKey.Enter)
            {
                key.Handled = true;
                await SearchFor(field.Value);
            }
            else if (key.Key is VirtualKey.Escape && (model.IsActive || field.Value.Length > 0))
            {
                key.Handled = true;
                ClearAndStay();
            }
        };
        submit.Click += async (_, _) => await SearchFor(field.Value);
        clear.Click += (_, _) => ClearAndStay();
        mineOnly.RegisterPropertyChangedCallback(Switch.ValueProperty, async (_, _) =>
        {
            if (mineOnly.Value != model.MineOnly)
            {
                await model.SetMineOnly(mineOnly.Value);
            }
        });
        failed.Action += async (_, _) => await model.Retry();
        nothing.Action += (_, _) => ClearAndStay();
        nothing.SizeChanged += (_, _) => RefreshEmptyBounds();
        older.Click += async (_, _) => await model.SearchOlder();

        model.PropertyChanged += (_, _) => Draw();
        Draw();
    }

    #endregion

    #region Properties

    /// <summary>True while results, or the lack of them, are shown in place of the crew.</summary>
    public bool IsActive => model.IsActive;

    internal Func<Guid, string?>? PictureOf { get; set; }

    /// <summary>Raised when the search starts or stops standing in place of the crew.</summary>
    public event Action? ActiveChanged;

    #endregion

    #region Public Methods

    /// <summary>Submit the editor's current value even if its last text change is still queued.</summary>
    internal Task SearchFor(string words)
    {
        field.Value = words;
        model.Query = words;
        return model.Search();
    }

    #endregion

    #region Private Methods

    // Clearing puts the person back in the box, so they can type the next words at once.
    private void ClearAndStay()
    {
        model.Clear();
        field.Value = string.Empty;
        field.TakeFocus();
    }

    private void Draw()
    {
        var state = model.State;
        var screen = ConversationSearchScreen.For(state, model.IsActive, model.Hits.Count > 0);

        if (mineOnly.Value != model.MineOnly)
        {
            mineOnly.Value = model.MineOnly;
        }

        ShowSearchActions();
        failed.Visibility = Shown(screen.ShowsFailed);
        failed.Cause = model.Problem ?? ConversationSearchViewModel.FailedTitle;
        var showingEmpty = screen.ShowsNothing && nothing.Visibility != Visibility.Visible;
        nothing.Visibility = Shown(screen.ShowsNothing);
        nothing.Title = model.NothingTitle;
        nothing.Cause = model.NothingExplanation;
        if (showingEmpty)
        {
            RefreshEmptyBounds();
        }

        older.Visibility = Shown(model.CanSearchOlder);
        results.Visibility = Shown(screen.ShowsResults);
        Say(model.Status);
        ShowHits(screen.ShowsResults ? model.Hits : []);
        ActiveChanged?.Invoke();
    }

    // The browser can place Clear before the empty message wraps. Refresh only that panel so the field keeps focus.
    private void RefreshEmptyBounds()
    {
        if (OperatingSystem.IsBrowser() && nothing.Visibility is Visibility.Visible)
        {
            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low,
                () => SemanticTree.PutBack(nothing));
        }
    }

    // A quiet search leaves the crew a single field. A changed query can be submitted by touch
    // as well as with Enter. Once searched, the same space returns the person to the crew.
    private void ShowSearchActions()
    {
        var query = field.Value.Trim();
        var changed = query.Length > 0 && query != model.Searched;
        var screen = ConversationSearchScreen.For(model.State, model.IsActive, model.Hits.Count > 0);
        mineOnly.Visibility = Shown(model.MineOnly || model.IsActive || query.Length > 0);
        submit.Visibility = Shown(changed);
        clear.Visibility = Shown(!changed && screen.ShowsClear && !screen.ShowsNothing);
    }

    private void Say(string? words)
    {
        status.Visibility = Shown(words is not null);

        if (status.Text != (words ?? string.Empty))
        {
            status.Text = words ?? string.Empty;
            FrameworkElementAutomationPeer.FromElement(status)?.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);
        }
    }

    // A row is kept for as long as its message is listed, so the focus stays on it while the list changes around it.
    private void ShowHits(IReadOnlyList<SearchHitRow> hits)
    {
        var kept = list.Children.OfType<FacetLink>().ToDictionary(link => (Guid)link.Tag);
        list.Children.Clear();

        foreach (var hit in hits)
        {
            var link = kept.GetValueOrDefault(hit.Key) ?? new FacetLink { Tag = hit.Key };
            Describe(link, hit);
            list.Children.Add(link);
        }
    }

    private void Describe(FacetLink link, SearchHitRow hit)
    {
        var avatar = new Avatar
        {
            BotName = hit.BotName,
            Hue = hit.BotHue,
            ImageUrl = PictureOf?.Invoke(hit.BotId),
            Size = (int)Tokens.Number("DvAvatar24"),
            VerticalAlignment = VerticalAlignment.Center,
        };
        var heading = new TextBlock { Text = hit.Heading, TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center };
        var top = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        top.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        top.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        Grid.SetColumn(heading, 1);
        top.Children.Add(avatar);
        top.Children.Add(heading);

        var column = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        column.Children.Add(top);
        column.Children.Add(Snippet(hit));
        column.Children.Add(Styles.Text(hit.Facts, "DvTextCaption"));

        link.Content = column;
        link.Address = hit.Href;
        link.Padding = Tokens.Space("DvSpace2", "DvSpace1");
        link.MinHeight = Targets.Minimum;
        AutomationProperties.SetName(link, hit.AccessibleName);
        ArrowKeyZone.SetIsItem(link, true);
        link.Refresh();
    }

    // The matched words are set in the heading weight, so a match is never shown by color alone.
    private static TextBlock Snippet(SearchHitRow hit)
    {
        var text = new TextBlock
        {
            TextWrapping = TextWrapping.Wrap,
            MaxLines = 3,
            TextTrimming = TextTrimming.CharacterEllipsis,
            FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightBody"],
        };
        var at = 0;

        foreach (var match in hit.Matches.Where(match => match.Start >= 0 && match.Start + match.Length <= hit.Snippet.Length).OrderBy(match => match.Start))
        {
            if (match.Start < at)
            {
                continue;
            }

            text.Inlines.Add(new Microsoft.UI.Xaml.Documents.Run { Text = hit.Snippet[at..match.Start] });
            text.Inlines.Add(new Microsoft.UI.Xaml.Documents.Run
            {
                Text = hit.Snippet.Substring(match.Start, match.Length),
                FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"],
            });
            at = match.Start + match.Length;
        }

        text.Inlines.Add(new Microsoft.UI.Xaml.Documents.Run { Text = hit.Snippet[at..] });
        return text;
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    #endregion
}
