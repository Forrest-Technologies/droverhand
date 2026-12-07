namespace Drover.Native.Pages;

/// <summary>
/// One rule in the Rules section: the rule as its sentence, its name, and what the server notes about it. A rule of
/// the bot's own, for an owner or an admin, has its switch and the buttons that change or remove it. A rule from a
/// bot above has none. A rule for all bots that is not locked has one switch in a bot's section, to let that bot off
/// it. On the Rules screen a rule for all bots also says whether it is locked and how many bots it is off for, and
/// has a lock switch.
/// </summary>
public sealed class RuleRowView : Border
{
    #region Private Fields

    private readonly TextBlock sentence = Styles.Text(null);

    private readonly TextBlock name = BotParts.Hint();

    private readonly StackPanel notes = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly Switch on = new() { Label = RulesSectionViewModel.SwitchLabel };

    private readonly Switch forBot = new() { Label = RulesSectionViewModel.ForBotSwitchLabel };

    private readonly Switch locked = new() { Label = RulesSectionViewModel.LockSwitchLabel };

    private readonly FlowPanel badges = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly IconButton change;

    private readonly IconButton remove;

    private readonly RulesSectionViewModel part;

    private readonly StackPanel actions;

    private BotRuleResponse rule;

    private bool showing;

    #endregion

    #region Constructors

    public RuleRowView(RulesSectionViewModel part, BotRuleResponse rule)
    {
        (this.part, this.rule) = (part, rule);
        change = new IconButton { Icon = IconName.Edit, Label = RulesSectionViewModel.ChangeLabel(rule) };
        remove = new IconButton { Icon = IconName.Remove, Label = RulesSectionViewModel.RemoveLabel(rule) };
        sentence.TextWrapping = TextWrapping.Wrap;
        sentence.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        var text = BotParts.Column("DvSpace1", sentence, name, badges, notes);
        var row = new WrapRow();
        row.Children.Add(text);
        on.OnChanged(() => showing, value => _ = part.SwitchRule(this.rule, value));
        forBot.OnChanged(() => showing, value => _ = part.SwitchForBot(this.rule, value));
        locked.OnChanged(() => showing, value => _ = part.SwitchLock(this.rule, value));
        change.Click += (_, _) => part.Edit(this.rule);
        remove.Click += (_, _) => _ = part.Remove(this.rule);
        actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        actions.Children.Add(on);
        actions.Children.Add(locked);
        actions.Children.Add(change);
        actions.Children.Add(remove);
        row.Children.Add(actions);
        row.Children.Add(forBot);

        Child = row;
        Padding = new(0, Tokens.Number("DvSpace3"), 0, Tokens.Number("DvSpace3"));
        BorderThickness = new(0, Tokens.Number("DvBorder"), 0, 0);
        this.WhenShownOrRethemed(() => BorderBrush = Tokens.Brush(this, "DvLine"));
    }

    #endregion

    #region Public Methods

    public void Show(BotRuleResponse shown, bool busy)
    {
        showing = true;
        rule = shown;
        sentence.Show(RuleWords.Sentence(shown));
        name.Show(shown.Inherited ? RulesSectionViewModel.InheritedLine(shown) : shown.Name);

        if (!notes.Children.OfType<TextBlock>().Select(note => note.Text).SequenceEqual(shown.Notes))
        {
            notes.Fill(shown.Notes.Select(note => (UIElement)BotParts.Small(note, "DvWarn")));
        }

        notes.Shown(shown.Notes.Count > 0);
        var said = part.ForAllBots ? RulesSectionViewModel.SpaceBadges(shown) : [];
        if (!badges.Children.OfType<Badge>().Select(badge => badge.Text).SequenceEqual(said))
        {
            badges.Children.Clear();
            foreach (var words in said)
            {
                badges.Children.Add(new Badge { Text = words });
            }
        }

        badges.Shown(said.Count > 0);
        on.About = forBot.About = locked.About = shown.Name;
        on.Show(shown.Enabled);
        forBot.Show(!shown.OffHere);
        forBot.Shown(part.CanSwitchForBot(shown));
        locked.Show(shown.Locked);
        locked.Shown(part.ForAllBots);
        actions.Shown(!shown.Inherited && part.CanChange);
        on.IsEnabled = forBot.IsEnabled = locked.IsEnabled = change.IsEnabled = remove.IsEnabled = !busy;
        change.Label = RulesSectionViewModel.ChangeLabel(shown);
        remove.Label = RulesSectionViewModel.RemoveLabel(shown);
        showing = false;
    }

    #endregion
}
