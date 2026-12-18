namespace Drover.Native.Pages;

/// <summary>
/// One bot in the list, then the bots it manages, set in beneath it behind a thin connector. The card opens the bot;
/// its name is the link a keyboard and a screen reader find, and the focus ring goes around the card.
/// </summary>
public sealed class CrewRow : StackPanel
{
    #region Private Fields

    private readonly ListCard card = new();

    #endregion

    #region Constructors

    public CrewRow(BotListViewModel list, CrewNode node, Action<string> open)
    {
        var bot = node.Bot;
        var portrait = new Avatar
        {
            BotName = bot.Name,
            Hue = BotListViewModel.Hue(bot),
            ImageUrl = list.PictureOf(bot),
            Size = 48,
            VerticalAlignment = VerticalAlignment.Center,
        };
        card.Leading = portrait;
        var actions = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
        var chat = new PlainButton
        {
            Content = "Chat",
            Ink = "DvEmber",
            MinWidth = Targets.Minimum,
            FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"],
        };
        AutomationProperties.SetName(chat, $"Chat with {bot.Name}");
        chat.Click += (_, _) => open(Addresses.Talk(bot.Id));
        actions.Children.Add(chat);
        card.Trailing = actions;
        card.SizeChanged += (_, change) =>
        {
            var wide = change.NewSize.Width >= (double)Styles.Dictionary["DvBreakPhone"];
            portrait.Size = wide ? 96 : 48;
            actions.Orientation = wide ? Orientation.Horizontal : Orientation.Vertical;
            if (OperatingSystem.IsBrowser())
            {
                DispatcherQueue.TryEnqueue(
                    Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () => SemanticTree.PutBack(card));
            }
        };

        var facts = list.Facts(bot);
        card.Title = bot.Name;
        card.Facts = facts.Handle;

        var details = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        if (facts.Role is { } role)
        {
            details.Children.Add(Detail(role));
        }

        if (bot.Status is "paused")
        {
            details.Children.Add(new Badge { Text = BotListViewModel.PausedBadge, Kind = BadgeKind.Warn });
        }

        if (facts.Maker is { } maker)
        {
            details.Children.Add(Detail(maker));
        }

        if (details.Children.Count > 0)
        {
            card.Status = details;
        }

        if (list.ShowsAddUnder)
        {
            var add = new IconButton { Icon = IconName.Plus, Label = BotListViewModel.AddUnderLabel(bot), VerticalAlignment = VerticalAlignment.Center };
            add.Click += (_, _) => list.Create(bot.Id);
            actions.Children.Add(add);
        }

        if (list.CanEdit)
        {
            card.Opened += () => open(Addresses.Bot(bot.Id));
        }

        Children.Add(card);

        if (node.Children.Count > 0)
        {
            var children = node.Children.Select(child => new CrewRow(list, child, open));
            Children.Add(new CrewBranch(children, BotListViewModel.BeneathName(bot)));
        }
    }

    #endregion

    #region Private Methods

    private static TextBlock Detail(string value)
    {
        var detail = Styles.Text(value, "DvTextCaption");
        detail.TextWrapping = TextWrapping.Wrap;
        detail.MaxLines = 2;
        detail.TextTrimming = TextTrimming.CharacterEllipsis;
        ToolTipService.SetToolTip(detail, value);
        return detail;
    }

    #endregion
}
