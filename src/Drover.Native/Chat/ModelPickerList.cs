namespace Drover.Native.Chat;

/// <summary>
/// The picker's one continuous list: the page of entries the view model holds, drawn through <see cref="Keyed"/> so a
/// row stays where it is when rows arrive above or below it. The list reports when the reader comes within a viewport
/// of either end and the view model grows its page that way, so every model is reached by scrolling alone. It also
/// carries the keyboard: arrows, Page and Home and End move the highlight through the view model, and a printable
/// key goes to the search box. When there is no list the one thing the picker has to say takes its place.
/// </summary>
internal sealed class ModelPickerList : Grid
{
    #region Private Fields

    private readonly ModelPickerViewModel model;

    private readonly bool touch;

    private readonly StackPanel strip = new();

    private readonly ScrollViewer scroll;

    private readonly StackPanel said = new() { Spacing = Tokens.Number("DvSpace2"), Padding = new(Tokens.Number("DvSpace3")) };

    private readonly TextBlock message = Styles.Text(null, "DvTextSecondary");

    private readonly Link action = new() { Text = "Try again" };

    private bool extendQueued;

    #endregion

    #region Constructors

    public ModelPickerList(ModelPickerViewModel model, bool touch)
    {
        this.model = model;
        this.touch = touch;
        scroll = new()
        {
            Content = strip,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollMode = ScrollMode.Disabled,
            IsTabStop = false,
        };
        AutomationProperties.SetName(strip, "Models");
        Pieces.SayWhenShown(message);
        said.Children.Add(message);
        said.Children.Add(action);
        said.Visibility = Visibility.Collapsed;
        Children.Add(scroll);
        Children.Add(said);

        action.Click += (_, _) => TakeAction();
        scroll.ViewChanged += (_, _) => QueueEvaluate();
        strip.KeyDown += (_, key) => Pressed(key);
    }

    #endregion

    #region Properties

    /// <summary>A model line was pressed, or Enter was pressed on it.</summary>
    public event Action<ModelPickerEntry>? Choose;

    /// <summary>A star was pressed.</summary>
    public event Action<ModelPickerEntry>? Star;

    /// <summary>A link of the list was followed, so the picker closes.</summary>
    public event Action? Followed;

    /// <summary>The key that goes in to the options was pressed on a model line.</summary>
    public event Action? OptionsRequested;

    /// <summary>A printable key was pressed while the list had the focus: the words for the search box.</summary>
    public event Action<string>? Typed;

    /// <summary>Draws what the view model has changed so far, for a key that moves the highlight and then needs the line to focus.</summary>
    public Action? Settle { get; set; }

    #endregion

    #region Public Methods

    /// <summary>Draws the page again after the view model changed it. A row the reader was looking at keeps its place.</summary>
    public void Draw(bool resetScroll = false)
    {
        var ready = model.State is ModelPickerState.Ready;
        scroll.Visibility = ready ? Visibility.Visible : Visibility.Collapsed;
        said.Visibility = ready ? Visibility.Collapsed : Visibility.Visible;
        if (!ready)
        {
            message.Text = model.StateMessage;
            action.Text = model.StateActionLabel ?? string.Empty;
            action.Address = model.StateActionHref;
            action.Visibility = model.StateActionLabel is null ? Visibility.Collapsed : Visibility.Visible;
            return;
        }

        var held = resetScroll ? null : FirstVisible();
        var names = model.Sections.ToDictionary(section => section.Key, section => section);
        var highlighted = model.Highlighted?.Key;
        Keyed.Sync(
            strip,
            model.Shown,
            entry => entry.Key,
            Create,
            (element, entry) => Update(element, entry, names, highlighted));

        if (resetScroll)
        {
            scroll.ChangeView(null, 0, null, disableAnimation: true);
        }
        else if (held is { } anchor && strip.Children.Contains(anchor.Element))
        {
            strip.UpdateLayout();
            scroll.ChangeView(null, TopOf(anchor.Element) - anchor.Top, null, disableAnimation: true);
        }

        QueueEvaluate();
    }

    /// <summary>Puts the reader on the highlighted line: it is in sight, and with <paramref name="focus"/> it has the focus.</summary>
    public void ShowHighlighted(bool focus, bool centered = false)
    {
        if (model.Highlighted is not { } entry || RowFor(entry.Key) is not { } row)
        {
            return;
        }

        strip.UpdateLayout();
        Reveal(row, centered);
        if (focus)
        {
            row.Button.Focus(FocusState.Keyboard);
        }
    }

    /// <summary>Puts a section's header at the top, as a jump does, with no animation.</summary>
    public void ShowSection(string sectionKey)
    {
        var header = strip.Children.OfType<FrameworkElement>().FirstOrDefault(element => element.Tag is string key && key == $"header:{sectionKey}");
        if (header is null)
        {
            return;
        }

        strip.UpdateLayout();
        scroll.ChangeView(null, TopOf(header), null, disableAnimation: true);
    }

    /// <summary>Moves the focus to the highlighted line, for the key that comes back from the options. False when there is none.</summary>
    public bool TakeFocus() => model.Highlighted is { } entry && RowFor(entry.Key)?.Button.Focus(FocusState.Keyboard) is true;

    #endregion

    #region Private Methods

    private static string? Printable(VirtualKey key) => key switch
    {
        >= VirtualKey.A and <= VirtualKey.Z => ((char)('a' + (key - VirtualKey.A))).ToString(),
        >= VirtualKey.Number0 and <= VirtualKey.Number9 => ((char)('0' + (key - VirtualKey.Number0))).ToString(),
        >= VirtualKey.NumberPad0 and <= VirtualKey.NumberPad9 => ((char)('0' + (key - VirtualKey.NumberPad0))).ToString(),
        VirtualKey.Subtract or (VirtualKey)189 => "-",
        VirtualKey.Decimal or (VirtualKey)190 => ".",
        VirtualKey.Divide or (VirtualKey)191 => "/",
        _ => null,
    };

    private static bool Down(VirtualKey key) =>
        Microsoft.UI.Input.InputKeyboardSource.GetKeyStateForCurrentThread(key).HasFlag(Windows.UI.Core.CoreVirtualKeyStates.Down);

    private ModelPickerRowView? RowFor(string key) =>
        strip.Children.OfType<ModelPickerRowView>().FirstOrDefault(row => row.Tag is string tag && tag == key);

    private double TopOf(UIElement element) => element.TransformToVisual(strip).TransformPoint(new(0, 0)).Y;

    // The first line that reaches into the viewport, and how far down it is, so it can be put back after a change above it.
    private (FrameworkElement Element, double Top)? FirstVisible()
    {
        foreach (var element in strip.Children.OfType<FrameworkElement>())
        {
            var top = TopOf(element) - scroll.VerticalOffset;
            if (top + element.ActualHeight > 0)
            {
                return (element, top);
            }
        }

        return null;
    }

    private void Reveal(FrameworkElement row, bool centered)
    {
        var top = TopOf(row);
        var bottom = top + row.ActualHeight;
        var (from, height) = (scroll.VerticalOffset, scroll.ViewportHeight);
        if (centered && (top < from || bottom > from + height))
        {
            scroll.ChangeView(null, Math.Max(0, top - ((height - row.ActualHeight) / 2)), null, disableAnimation: true);
        }
        else if (top < from)
        {
            scroll.ChangeView(null, top, null, disableAnimation: true);
        }
        else if (bottom > from + height)
        {
            scroll.ChangeView(null, bottom - height, null, disableAnimation: true);
        }
    }

    // One step at a time, after the layout of the last one: a viewport near either end grows the page that way, and
    // the line at the top tells the view model which section is in view.
    private void QueueEvaluate()
    {
        if (extendQueued)
        {
            return;
        }

        extendQueued = true;
        _ = DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
        {
            extendQueued = false;
            Evaluate();
        });
    }

    private void Evaluate()
    {
        if (scroll.ViewportHeight <= 0 || model.State is not ModelPickerState.Ready)
        {
            return;
        }

        var (offset, viewport) = (scroll.VerticalOffset, scroll.ViewportHeight);
        if (offset < viewport && model.ReachedStart())
        {
            return;
        }

        if (scroll.ScrollableHeight - offset < viewport && model.ReachedEnd())
        {
            return;
        }

        if (FirstVisible() is { Element.Tag: string first })
        {
            model.ShowingFrom(first);
        }
    }

    private void Pressed(KeyRoutedEventArgs key)
    {
        var section = Down(VirtualKey.Control);
        bool? moved = key.Key switch
        {
            VirtualKey.Down => section ? model.NextSection() : model.MoveNext(),
            VirtualKey.Up => section ? model.PreviousSection() : model.MovePrevious(),
            VirtualKey.PageDown => model.PageDown(),
            VirtualKey.PageUp => model.PageUp(),
            VirtualKey.Home => model.First(),
            VirtualKey.End => model.Last(),
            _ => null,
        };

        if (moved is not null)
        {
            key.Handled = true;
            Settle?.Invoke();
            ShowHighlighted(focus: true);
        }
        else if (key.Key is VirtualKey.Right)
        {
            key.Handled = true;
            OptionsRequested?.Invoke();
        }
        else if (!section && !Down(VirtualKey.Menu) && Printable(key.Key) is { } typed)
        {
            key.Handled = true;
            Typed?.Invoke(typed);
        }
    }

    private void TakeAction()
    {
        if (model.State is ModelPickerState.Failed)
        {
            _ = model.Retry();
        }
        else if (model.State is ModelPickerState.NoMatch)
        {
            model.ClearSearch();
        }
        else
        {
            Followed?.Invoke();
        }
    }

    private FrameworkElement Create(ModelPickerEntry entry)
    {
        switch (entry.Kind)
        {
            case ModelPickerEntryKind.Model:
                var row = new ModelPickerRowView(touch);
                row.Chosen += view => Choose?.Invoke(view.Entry!);
                row.Starred += view => Star?.Invoke(view.Entry!);
                return row;
            case ModelPickerEntryKind.Header:
                var header = Pieces.PartTitle(entry.Label);
                header.Margin = new(Tokens.Number("DvSpace3"), Tokens.Number("DvSpace3"), Tokens.Number("DvSpace3"), Tokens.Number("DvSpace1"));
                return header;
            case ModelPickerEntryKind.Unavailable:
                var problem = Styles.Text(null, "DvTextSecondary");
                problem.Margin = new(0);
                var follow = Follow(string.Empty, null);
                return new StackPanel
                {
                    Spacing = Tokens.Number("DvSpace1"),
                    Margin = new(Tokens.Number("DvSpace3"), 0, Tokens.Number("DvSpace3"), Tokens.Number("DvSpace2")),
                    Children = { problem, follow },
                };
            default:
                var add = Follow(entry.Label, entry.Href);
                add.Margin = new(Tokens.Number("DvSpace3"), Tokens.Number("DvSpace2"), Tokens.Number("DvSpace3"), Tokens.Number("DvSpace2"));
                return add;
        }
    }

    private Link Follow(string text, string? address)
    {
        var link = new Link { Text = text, Address = address, MinHeight = Tokens.Number(touch ? "DvTargetTouch" : "DvTargetPointer"), FontSize = Tokens.Number("DvText13") };
        link.Click += (_, _) => Followed?.Invoke();
        return link;
    }

    private static void Update(FrameworkElement element, ModelPickerEntry entry, IReadOnlyDictionary<string, ModelPickerSection> sections, string? highlighted)
    {
        switch (element)
        {
            case ModelPickerRowView row:
                row.Show(entry, ModelPickerRowView.ConnectionOf(entry, sections), entry.Key == highlighted);
                break;
            case TextBlock header:
                header.Text = entry.Label;
                break;
            case StackPanel { Children: [TextBlock problem, Link follow] }:
                problem.Text = entry.Problem ?? string.Empty;
                follow.Text = entry.ActionLabel ?? string.Empty;
                follow.Address = entry.Href;
                break;
        }
    }

    #endregion
}
