namespace Drover.Native.Chat;

/// <summary>Draws only the current page of a card's read-only rows.</summary>
internal sealed class CardRows<T> : StackPanel
{
    #region Private Fields

    private readonly ListWindow<int> window = new(Key) { Page = 24, Most = 24, Step = 12 };

    private readonly Button earlier;

    private readonly Button later;

    private readonly StackPanel rows;

    private readonly Func<T, UIElement> draw;

    private IReadOnlyList<T> items = [];

    #endregion

    #region Constructors

    public CardRows(string id, string earlierLabel, string laterLabel, Func<T, UIElement> draw)
    {
        this.draw = draw;
        Spacing = Tokens.Number("DvSpace2");
        rows = new StackPanel();
        AutomationProperties.SetAutomationId(rows, id);
        earlier = new Button { Content = earlierLabel, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };
        later = new Button { Content = laterLabel, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };
        earlier.Click += (_, _) =>
        {
            window.ShowEarlier();
            Draw();
            if (earlier.Visibility == Visibility.Collapsed)
            {
                Pieces.FocusWhenShown(later, later.TakeFocus);
            }
        };
        later.Click += (_, _) =>
        {
            window.ShowLater();
            Draw();
            if (later.Visibility == Visibility.Collapsed)
            {
                Pieces.FocusWhenShown(earlier, earlier.TakeFocus);
            }
        };
        AutomationProperties.SetAutomationId(earlier, $"{id}Earlier");
        AutomationProperties.SetAutomationId(later, $"{id}Later");
        Children.Add(earlier);
        Children.Add(rows);
        Children.Add(later);
    }

    #endregion

    #region Public Methods

    public void Show(IReadOnlyList<T> values)
    {
        items = values;
        window.Show([.. Enumerable.Range(0, items.Count)]);
        if (items.Count > 0)
        {
            window.Reach(Key(0));
        }

        Draw();
    }

    #endregion

    #region Private Methods

    private void Draw()
    {
        earlier.Visibility = window.Earlier > 0 ? Visibility.Visible : Visibility.Collapsed;
        later.Visibility = window.Later > 0 ? Visibility.Visible : Visibility.Collapsed;
        rows.Children.Clear();
        foreach (var index in window.Shown)
        {
            rows.Children.Add(draw(items[index]));
        }
    }

    private static string Key(int index) => index.ToString(System.Globalization.CultureInfo.InvariantCulture);

    #endregion
}
