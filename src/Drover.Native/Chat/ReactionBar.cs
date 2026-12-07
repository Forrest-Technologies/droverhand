namespace Drover.Native.Chat;

/// <summary>
/// The reaction bar at the top of a message's menu: one row of six icon buttons, in reaction key order, each named and
/// described by its key. Left and Right move through them and Home and End jump, as an <see cref="ArrowKeyZone"/>
/// does. Down leaves the bar for the menu's first action; the menu sends Up back to the first button. A reaction the
/// person already chose stands on <c>DvBg3</c> with its icon in <c>DvEmber</c> and its toggle state exposed.
/// </summary>
public sealed class ReactionBar : Grid
{
    #region Private Fields

    private readonly ArrowKeyZone zone = new() { Label = ChatRows.ReactionsLabel, MovesVertically = false };

    private readonly StackPanel row = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = Tokens.Number("DvSpace1"),
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private readonly Dictionary<string, IconButton> buttons = [];

    private Func<string, Task>? save;

    #endregion

    #region Constructors

    public ReactionBar()
    {
        foreach (var key in ChatRows.ReactionOrder)
        {
            var button = new IconButton
            {
                Icon = IconOf(key),
                Label = ChatRows.ReactionName(key),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
            };
            ArrowKeyZone.SetIsItem(button, true);
            button.Click += async (_, _) => await Choose(key);
            buttons[key] = button;
            row.Children.Add(button);
        }

        zone.Items = row;
        zone.KeyDown += LeaveDown;
        Children.Add(zone);
        AutomationProperties.SetName(this, ChatRows.ReactionsLabel);
    }

    #endregion

    #region Properties

    /// <summary>What Down does when the focus is on one of the buttons: the menu moves to its first action.</summary>
    public Action? MoveDown { get; set; }

    #endregion

    #region Public Methods

    /// <summary>Shows which reactions are the person's own on this message, and what choosing one asks for.</summary>
    public void Show(ChatMessage message, Func<string, Task> react)
    {
        save = react;
        HashSet<string> mine = [.. message.Reactions.Where(summary => summary.Mine).Select(summary => summary.Key)];

        foreach (var (key, button) in buttons)
        {
            var chosen = mine.Contains(key);
            button.Ink = chosen ? "DvEmber" : "DvText2";
            button.Pressed = chosen;
        }
    }

    /// <summary>The first button, where the menu puts the focus when it opens.</summary>
    public Pressable? FirstItem() => row.Children.OfType<IconButton>().FirstOrDefault(button => button.IsEnabled);

    #endregion

    #region Private Methods

    private async Task Choose(string key)
    {
        if (save is { } react)
        {
            await react(key);
        }
    }

    private void LeaveDown(object sender, KeyRoutedEventArgs key)
    {
        if (key.Key is VirtualKey.Down && MoveDown is { } move)
        {
            key.Handled = true;
            move();
        }
    }

    internal static IconName IconOf(string key) => key switch
    {
        "love" => IconName.Heart,
        "good" => IconName.ThumbUp,
        "bad" => IconName.ThumbDown,
        "laugh" => IconName.Laugh,
        "emphasis" => IconName.Emphasis,
        _ => IconName.Question,
    };

    #endregion
}
