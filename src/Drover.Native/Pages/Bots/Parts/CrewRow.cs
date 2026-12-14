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
        card.Leading = new Avatar
        {
            BotName = bot.Name,
            Hue = BotListViewModel.Hue(bot),
            ImageUrl = list.PictureOf(bot),
            Size = 32,
            VerticalAlignment = VerticalAlignment.Center,
        };
        var facts = list.Facts(bot);
        card.Title = bot.Name;
        card.Facts = facts.Handle;

        var details = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
        if (bot.Status is "paused")
        {
            details.Children.Add(new Badge { Text = BotListViewModel.PausedBadge, Kind = BadgeKind.Warn });
        }

        details.Children.Add(ModelName(facts.Model));
        card.Status = facts.Maker is null ? details : BotParts.Column("DvSpace1", details, BotParts.Hint(facts.Maker));

        if (list.ShowsAddUnder)
        {
            var add = new IconButton { Icon = IconName.Plus, Label = BotListViewModel.AddUnderLabel(bot), VerticalAlignment = VerticalAlignment.Center };
            add.Click += (_, _) => list.Create(bot.Id);
            card.Trailing = add;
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

    private static Grid ModelName(string model)
    {
        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace1") };
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        var name = Styles.Text(model, "DvTextCaption");
        name.TextWrapping = TextWrapping.NoWrap;
        name.TextTrimming = TextTrimming.CharacterEllipsis;
        ToolTipService.SetToolTip(name, model);
        Grid.SetColumn(name, 1);
        row.Children.Add(new Icon { NameOfIcon = IconName.Model, Size = 16, ColorToken = "DvText3", VerticalAlignment = VerticalAlignment.Center });
        row.Children.Add(name);
        return row;
    }

    #endregion
}
