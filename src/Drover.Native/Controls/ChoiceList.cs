namespace Drover.Native.Controls;

/// <summary>A picker in the conversation's scroll view, with a bounded window over its options.</summary>
internal sealed class ChoiceList : Grid
{
    #region Private Fields

    private readonly StackPanel column = new();

    private readonly StackPanel rows = new();

    private readonly ArrowKeyZone keys = new();

    private readonly Button earlier = new() { Content = "Earlier choices", Kind = ButtonKind.Quiet };

    private readonly Button later = new() { Content = "More choices", Kind = ButtonKind.Quiet };

    private readonly ListWindow<Option> window = new(option => option.Key) { Page = 30, Most = 30, Step = 15 };

    private IReadOnlyList<Option> items = [];

    private IReadOnlyList<int> selected = [];

    private bool other;

    private bool disabled;

    private bool multiple;

    private int keyboardIndex;

    #endregion

    #region Constructors

    public ChoiceList()
    {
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
        column.Children.Add(earlier);
        column.Children.Add(rows);
        column.Children.Add(later);
        keys.Items = column;
        Children.Add(keys);
    }

    #endregion

    #region Public Methods

    public event Action<int>? Chosen;

    public void SetChoices(string label, IReadOnlyList<string> choices, bool many)
    {
        multiple = many;
        keys.Label = label;
        items = [.. choices.Select((choice, index) => new Option(index, choice)), new Option(choices.Count, "Something else")];
        window.Show(items);
        window.Reach(items[0].Key);
        Draw();
    }

    public void Selected(IReadOnlyList<int> indexes, bool somethingElse, bool isDisabled)
    {
        (selected, other, disabled) = (indexes, somethingElse, isDisabled);
        Draw();
    }

    public void FocusOther()
    {
        keyboardIndex = items.Count - 1;
        window.Reach(items[^1].Key);
        Draw();
        FocusRow(items[^1]);
    }

    #endregion

    #region Private Methods

    private void Draw()
    {
        earlier.Visibility = window.Earlier > 0 ? Visibility.Visible : Visibility.Collapsed;
        later.Visibility = window.Later > 0 ? Visibility.Visible : Visibility.Collapsed;
        if (window.Shown.Count > 0 && !window.Shown.Any(option => option.Index == keyboardIndex))
        {
            keyboardIndex = window.Shown[0].Index;
        }

        Keyed.Sync(rows, window.Shown, option => option.Key, Create, (row, option) =>
        {
            row.Selected = option.Index == items.Count - 1 ? other : selected.Contains(option.Index);
            row.IsEnabled = !disabled;
            row.IsTabStop = option.Index == keyboardIndex;
        });
    }

    private ChoiceRow Create(Option option)
    {
        var row = new ChoiceRow(option.Label, multiple);
        row.Chosen += () =>
        {
            keyboardIndex = option.Index;
            Chosen?.Invoke(option.Index);
        };
        row.KeyDown += (_, key) => Move(option.Index, key);
        return row;
    }

    private void Move(int index, KeyRoutedEventArgs key)
    {
        var next = key.Key switch
        {
            VirtualKey.Down or VirtualKey.Right => Math.Min(index + 1, items.Count - 1),
            VirtualKey.Up or VirtualKey.Left => Math.Max(index - 1, 0),
            VirtualKey.Home => 0,
            VirtualKey.End => items.Count - 1,
            _ => -1,
        };
        if (next < 0)
        {
            return;
        }

        key.Handled = true;
        keyboardIndex = next;
        if (window.Reach(items[next].Key) && !window.Shown.Any(option => option.Index == index))
        {
            // Move focus off the old row before the change removes it from the focus tree.
            for (var parent = VisualTreeHelper.GetParent(this); parent is not null; parent = VisualTreeHelper.GetParent(parent))
            {
                if (parent is ScrollViewer scroller)
                {
                    scroller.Focus(FocusState.Programmatic);
                    break;
                }
            }
        }

        Draw();
        FocusRow(items[next]);
        if (!multiple && next < items.Count - 1)
        {
            Chosen?.Invoke(next);
        }
    }

    private void FocusRow(Option option)
    {
        if (rows.Children.OfType<ChoiceRow>().FirstOrDefault(row => Equals(row.Tag, option.Key)) is { } row)
        {
            Pieces.FocusWhenShown(row, () => DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
            {
                if (row.IsLoaded && row.IsEnabled && keyboardIndex == option.Index)
                {
                    row.TakeFocus();
                }
            }));
        }
    }

    private sealed record Option(int Index, string Label)
    {
        public string Key => Index.ToString(System.Globalization.CultureInfo.InvariantCulture);
    }

    #endregion
}
