namespace Drover.Native.Chat;

/// <summary>
/// What the picker draws, in the shape of the window: on a wide window the rail of sections, the search box over the
/// list, and the options of the highlighted model beside it; on a phone the search box, the options strip, the row of
/// section chips and the list, one under the other. It draws what <see cref="ModelPickerViewModel"/> holds and tells
/// it what the person did. It has no rule of its own about what a choice closes: the view model says.
/// </summary>
internal sealed class ModelPickerView : Grid
{
    #region Private Fields

    private readonly ModelPickerViewModel model;

    private readonly bool wide;

    private readonly SearchBox search = new() { Label = "Search models", Id = "ModelPickerSearch" };

    private readonly TextBlock matches = Styles.Text(null, "DvTextCaption");

    private readonly ModelPickerList list;

    private readonly ModelPickerRail rail;

    private readonly ModelPickerOptions options;

    private readonly Border railHost = new();

    private readonly Border optionsHost = new();

    private bool dirty;

    private bool resetScroll;

    private bool flushQueued;

    private double listHeight = double.NaN;

    #endregion

    #region Constructors

    public ModelPickerView(ModelPickerViewModel model, bool wide)
    {
        this.model = model;
        this.wide = wide;
        var touch = !wide || Targets.IsCoarse;
        list = new(model, touch);
        rail = new(tiles: wide, key => Jump(key));
        options = new(panel: wide, value => _ = ChooseOption(effort: true, value), value => _ = ChooseOption(effort: false, value));

        search.MinHeight = Tokens.Number(touch ? "DvTargetTouch" : "DvTargetPointer");
        matches.Margin = new(Tokens.Number("DvSpace1"), 0, 0, 0);
        matches.Visibility = Visibility.Collapsed;
        Pieces.SayWhenShown(matches);
        AutomationProperties.SetLiveSetting(matches, AutomationLiveSetting.Polite);

        if (wide)
        {
            BuildWide();
        }
        else
        {
            BuildPhone();
        }

        list.Choose += entry => _ = Choose(entry);
        list.Star += entry => _ = model.ToggleFavorite(entry);
        list.Followed += () => CloseRequested?.Invoke();
        list.OptionsRequested += () => options.TakeFocus();
        list.Typed += words => search.Append(words);
        list.Settle = Flush;
        search.ValueChanged += (_, _) => Search();
        search.KeyDown += (_, key) => SearchKey(key);
        // Escape is answered on the way down, before the sheet around the picker can take it: words first, then the picker.
        PreviewKeyDown += (_, key) =>
        {
            UsedKeyboard = true;
            if (key.Key is VirtualKey.Escape)
            {
                key.Handled = true;
                Escape();
            }
        };
        PointerPressed += (_, _) => UsedKeyboard = false;

        model.PropertyChanged += Changed;
        Unloaded += (_, _) => model.PropertyChanged -= Changed;
        this.WhenShownOrRethemed(Paint);
        Loaded += (_, _) => Present();
        Refresh();
    }

    #endregion

    #region Properties

    /// <summary>The picker has nothing more to ask: a choice closed it, or Escape did.</summary>
    public event Action? CloseRequested;

    /// <summary>True while the last thing the person did was a key, so the focus goes back to the control that opened the picker.</summary>
    public bool UsedKeyboard { get; private set; }

    /// <summary>
    /// The height of the flyout while it holds a list, so that it does not change size as a search narrows it. A message
    /// with no list, where nothing could be read or there is nothing to read, takes only the room it needs.
    /// </summary>
    public double ListHeight
    {
        get => listHeight;
        set
        {
            listHeight = value;
            ShowHeight();
        }
    }

    #endregion

    #region Private Methods

    private void BuildWide()
    {
        ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        ColumnDefinitions.Add(new() { Width = GridLength.Auto });

        var body = new Grid { Padding = new(Tokens.Number("DvSpace2")), RowSpacing = Tokens.Number("DvSpace1") };
        body.RowDefinitions.Add(new() { Height = GridLength.Auto });
        body.RowDefinitions.Add(new() { Height = GridLength.Auto });
        body.RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        SetRow(matches, 1);
        SetRow(list, 2);
        body.Children.Add(search);
        body.Children.Add(matches);
        body.Children.Add(list);
        SetColumn(body, 1);

        railHost.Child = rail;
        railHost.Width = Math.Max(Tokens.Number("DvPickerRail"),
            Targets.Minimum + (2 * Tokens.Number("DvSpace2")) + Tokens.Number("DvBorder"));
        railHost.BorderThickness = new(0, 0, Tokens.Number("DvBorder"), 0);
        var scrolling = new ScrollViewer
        {
            Content = options,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollMode = ScrollMode.Disabled,
            IsTabStop = false,
            Width = Tokens.Number("DvPickerOptions"),
        };
        optionsHost.Child = scrolling;
        optionsHost.BorderThickness = new(Tokens.Number("DvBorder"), 0, 0, 0);
        SetColumn(optionsHost, 2);
        optionsHost.PreviewKeyDown += (_, key) =>
        {
            if (key.Key is VirtualKey.Left && list.TakeFocus())
            {
                key.Handled = true;
            }
        };

        // The list comes first so that Tab goes from the search box through the list, and on to the rail and the options.
        Children.Add(body);
        Children.Add(railHost);
        Children.Add(optionsHost);
    }

    private void BuildPhone()
    {
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        RowSpacing = Tokens.Number("DvSpace1");

        var top = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        top.Children.Add(search);
        top.Children.Add(matches);
        // A rich model's effort and search choices may wrap across several rows. Let them scroll
        // together with the section shortcuts, keeping results reachable above a phone keyboard.
        var choices = new ScrollViewer
        {
            Content = new StackPanel { Spacing = Tokens.Number("DvSpace1"), Children = { options, rail } },
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollMode = ScrollMode.Disabled,
            IsTabStop = false,
        };
        SizeChanged += (_, _) => FitChoices();
        top.SizeChanged += (_, _) => FitChoices();
        SetRow(choices, 1);
        SetRow(list, 2);
        Children.Add(top);
        Children.Add(choices);
        Children.Add(list);

        void FitChoices()
        {
            // Keep a section title and one complete result above the keyboard. The match count
            // appears only during a search, so measure the actual space above the choices.
            var result = (2 * Tokens.Number("DvTargetTouch")) + Tokens.Number("DvSpace3");
            var room = ActualHeight - top.ActualHeight - (2 * RowSpacing) - result;
            choices.MaxHeight = Math.Max(Targets.Minimum, Math.Min(ActualHeight / 2, room));
        }
    }

    private void Paint()
    {
        var line = Tokens.Brush(this, "DvLine");
        railHost.BorderBrush = line;
        optionsHost.BorderBrush = line;
    }

    // The list shows the model that answers and the focus goes where a person will type, once the page is laid out.
    private void Present()
    {
        _ = DispatcherQueue.TryEnqueue(() =>
        {
            list.Draw(resetScroll: true);
            list.ShowHighlighted(focus: false, centered: true);
            if (wide)
            {
                search.TakeFocus();
            }
        });
    }

    // Many changes arrive for one choice, so they are drawn once, after the last of them.
    private void Changed(object? sender, PropertyChangedEventArgs change)
    {
        dirty = true;
        if (flushQueued)
        {
            return;
        }

        flushQueued = true;
        _ = DispatcherQueue.TryEnqueue(() =>
        {
            flushQueued = false;
            Flush();
        });
    }

    // Draws what the view model changed, once for however many changes there were.
    private void Flush()
    {
        if (!dirty)
        {
            return;
        }

        dirty = false;
        Refresh();
    }

    private void Refresh()
    {
        var reset = resetScroll;
        resetScroll = false;
        if (search.Value.Trim() != model.Query)
        {
            search.Value = model.Query;
        }

        var sections = model.Sections.ToDictionary(section => section.Key, section => section);
        list.Draw(reset);
        rail.Show(model.Sections);
        // A single section already has a heading and nowhere else to jump.
        rail.Visibility = model.State is ModelPickerState.Ready && model.Sections.Count > 1 ? Visibility.Visible : Visibility.Collapsed;
        railHost.Visibility = rail.Visibility;
        ShowHeight();
        options.Show(model, model.Highlighted is { } entry ? ModelPickerRowView.ConnectionOf(entry, sections) : string.Empty);
        var has = model.HasOptions && model.State is ModelPickerState.Ready;
        options.Visibility = optionsHost.Visibility = has ? Visibility.Visible : Visibility.Collapsed;
        SayMatches();
    }

    private void ShowHeight()
    {
        if (wide)
        {
            Height = model.State is ModelPickerState.Failed or ModelPickerState.Empty ? double.NaN : listHeight;
        }
    }

    // While a search is on, the number of models it found, said in words where a screen reader will hear it.
    private void SayMatches()
    {
        if (model.Query.Length == 0 || model.State is not ModelPickerState.Ready)
        {
            matches.Visibility = Visibility.Collapsed;
            return;
        }

        var unavailable = model.Sections.Count(section => section.Kind is ModelPickerSectionKind.Unavailable);
        var found = model.TotalCount - model.Sections.Count - unavailable;
        matches.Text = found == 1 ? "1 model matches" : $"{found} models match";
        matches.Visibility = Visibility.Visible;
    }

    private void Search()
    {
        if (search.Value.Trim() != model.Query)
        {
            resetScroll = true;
            model.Query = search.Value;
        }
    }

    private void SearchKey(KeyRoutedEventArgs key)
    {
        switch (key.Key)
        {
            case VirtualKey.Down when model.Highlighted is not null:
                key.Handled = list.TakeFocus();
                break;
            case VirtualKey.Enter when model.Highlighted is { } entry:
                key.Handled = true;
                _ = Choose(entry);
                break;
        }
    }

    // Escape empties a search that has words and closes the picker when it has none.
    private void Escape()
    {
        if (search.Value.Length > 0)
        {
            search.Value = string.Empty;
        }
        else
        {
            CloseRequested?.Invoke();
        }
    }

    private void Jump(string sectionKey)
    {
        resetScroll = false;
        model.JumpTo(sectionKey);
        Flush();
        list.ShowSection(sectionKey);
    }

    private async Task Choose(ModelPickerEntry entry)
    {
        if (await model.Choose(entry))
        {
            CloseRequested?.Invoke();
        }
    }

    private async Task ChooseOption(bool effort, string value)
    {
        if (model.Highlighted is not { } entry)
        {
            return;
        }

        var closes = effort ? await model.ChooseEffort(entry, value) : await model.ChooseWebSearch(entry, value);
        if (closes)
        {
            CloseRequested?.Invoke();
        }
    }

    #endregion
}
