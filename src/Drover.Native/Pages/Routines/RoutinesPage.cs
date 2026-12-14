namespace Drover.Native.Pages;

/// <summary>
/// What will run next in the space. Its job: see what the bots will do on their own and when, and get to the bot that
/// does it. Owners and admins read every routine, grouped by the day each runs next in their own time zone, with the
/// ones that are off apart. A member reads the routines that run as them and can turn one off.
/// </summary>
public sealed class RoutinesPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly RoutinesPageViewModel model = Make<RoutinesPageViewModel>();

    private readonly ContentPresenter notice = new();

    private readonly StackPanel ready = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly TextBlock memberNote = Styles.Text(RoutinesPageViewModel.MemberNote, "DvTextSecondary");

    private readonly HiddenStatus announcement = new();

    private readonly StackPanel upcoming = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly Disclosure off = new() { Title = RoutinesPageViewModel.TurnedOffTitle, Dense = true, SummaryWraps = false };

    private readonly StackPanel offRows = new() { Spacing = Tokens.Number("DvSpace2") };

    // A space may hold any number of routines, so a page of each list is drawn and the rest is a step away.
    private readonly ListWindow<RoutineListRow> offWindow = new(row => row.Id.ToString()) { Page = 30, Most = 60, Step = 15 };

    private readonly TextBlock paging = Styles.Text("Loading more routines.", "DvTextCaption");

    private readonly Button retry = new()
    {
        Content = RoutinesPageViewModel.TryAgain,
        Kind = ButtonKind.Quiet,
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private readonly StatusNote pageProblem = new() { Kind = NoteKind.Danger };

    private string? noticeShown;

    #endregion

    #region Constructors

    public RoutinesPage()
    {
        Content = layout;
        layout.Body.Add(new ScreenHeader { Title = RoutinesPageViewModel.Heading });
        layout.Body.Add(Styles.Text(RoutinesPageViewModel.Job, "DvTextParagraph"));
        layout.Body.Add(notice);
        layout.Body.Add(ready);

        memberNote.TextWrapping = TextWrapping.Wrap;
        off.Body = offRows;
        ready.Children.Add(memberNote);
        ready.Children.Add(upcoming);
        ready.Children.Add(off);
        AutomationProperties.SetLiveSetting(paging, AutomationLiveSetting.Polite);
        ready.Children.Add(paging);
        ready.Children.Add(pageProblem);
        ready.Children.Add(retry);
        ready.Children.Add(announcement);
        retry.Click += async (_, _) => await model.LoadRemaining();

        model.PropertyChanged += (_, _) => Refresh();
        Unloaded += (_, _) => model.Leave();
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => RoutinesPageViewModel.Title;

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => model.Open();

    private void Refresh()
    {
        ShowNotice();
        var listed = model.State is RoutinesPageState.Listed;
        ready.Shown(listed);

        if (!listed)
        {
            return;
        }

        announcement.Say(model.Announcement);
        memberNote.Shown(!model.SeesTheSpace);
        ShowUpcoming();
        ShowOff();
        paging.Shown(model.LoadingMore);
        pageProblem.Show(model.LoadMoreProblem);
        retry.Shown(model.LoadMoreProblem is not null);
    }

    private void ShowUpcoming()
    {
        var upcomingWindow = model.UpcomingWindow;
        var rows = model.Upcoming;
        upcomingWindow.Show(rows);
        upcoming.Shown(rows.Count > 0);
        List<UIElement> shown = [];

        if (upcomingWindow.Earlier > 0)
        {
            shown.Add(Step("Earlier routines", upcomingWindow.ShowEarlier));
        }

        string? day = null;
        List<UIElement> group = [];
        foreach (var row in upcomingWindow.Shown)
        {
            if (row.Group != day)
            {
                Close(shown, day, group);
                (day, group) = (row.Group, []);
            }

            group.Add(Line(row));
        }

        Close(shown, day, group);

        if (upcomingWindow.Later > 0)
        {
            shown.Add(Step("More routines", upcomingWindow.ShowLater));
        }

        upcoming.Fill(shown);
    }

    // One day: its heading, then its rows as one list under that name.
    private static void Close(List<UIElement> shown, string? day, List<UIElement> group)
    {
        if (day is null || group.Count == 0)
        {
            return;
        }

        var heading = Styles.Text(day, "DvTextLabel");
        AutomationProperties.SetHeadingLevel(heading, AutomationHeadingLevel.Level2);
        var list = new NamedGroup(day, "DvSpace2") { Role = AutomationControlType.List };
        list.Fill(group);
        shown.Add(BotParts.Column("DvSpace2", heading, list));
    }

    private void ShowOff()
    {
        var rows = model.Off;
        off.Shown(rows.Count > 0);
        off.Summary = model.OffSummary;
        offWindow.Show(rows);
        List<UIElement> shown = [];

        if (offWindow.Earlier > 0)
        {
            shown.Add(Step("Earlier routines", offWindow.ShowEarlier));
        }

        shown.AddRange(offWindow.Shown.Select(Line));

        if (offWindow.Later > 0)
        {
            shown.Add(Step("More routines", offWindow.ShowLater));
        }

        offRows.Fill(shown);
    }

    private Button Step(string label, Func<bool> move)
    {
        var button = new Button { Content = label, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };
        button.Click += (_, _) =>
        {
            move();
            Refresh();
        };
        return button;
    }

    // The time first, since it is what decides whether a person reads on; then the bot, what it is sent, and how it went.
    private UIElement Line(RoutineListRow row)
    {
        var words = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        words.Children.Add(Heading(row));
        words.Children.Add(Wrapped(row.Sentence, "DvTextParagraph"));

        if (row.Cron is not null)
        {
            words.Children.Add(BotParts.Mono(row.Cron));
        }

        words.Children.Add(Trimmed(row.Prompt, "DvTextSecondary"));
        words.Children.Add(Wrapped(row.Last, "DvTextCaption"));

        if (row.Note is not null)
        {
            words.Children.Add(Wrapped(row.Note, "DvTextCaption"));
        }

        if (row.Href is { } href)
        {
            if (row.Problem is not null)
            {
                words.Children.Add(Wrapped(row.Problem, "DvTextCaption"));
            }

            var link = new FacetLink
            {
                Address = href,
                Fill = "DvBg1",
                HoverFill = "DvBg2",
                Ink = "DvText",
                Padding = Tokens.Space("DvSpace3", "DvSpace2"),
                MinHeight = Targets.Minimum,
                Content = words,
            };
            AutomationProperties.SetName(link, row.Name);
            link.Refresh();
            return link;
        }

        if (row.CanTurnOff || row.Problem is not null)
        {
            words.Children.Add(Controls(row));
        }

        var card = PageParts.Card(words);
        AutomationProperties.SetName(card, row.Name);
        return card;
    }

    private StackPanel Controls(RoutineListRow row)
    {
        var controls = new StackPanel { Spacing = Tokens.Number("DvSpace2") };

        if (row.Problem is not null)
        {
            var problem = new StatusNote { Kind = NoteKind.Danger };
            problem.Show(row.Problem);
            controls.Children.Add(problem);
        }

        if (row.CanTurnOff)
        {
            var turnOff = new Button { Content = RoutinesPageViewModel.TurnOff, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };
            AutomationProperties.SetName(turnOff, $"{RoutinesPageViewModel.TurnOff}: {row.Sentence}");
            turnOff.Click += async (_, _) => await model.Stop(row.Id);
            controls.Children.Add(turnOff);
        }

        return controls;
    }

    private static Grid Heading(RoutineListRow row)
    {
        var line = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        if (row.Time is not null)
        {
            var time = Styles.Text(row.Time, "DvTextLabel");
            time.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"];
            time.VerticalAlignment = VerticalAlignment.Center;
            line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            line.Children.Add(time);
        }

        var avatar = new Avatar { BotName = row.BotName, Hue = row.Hue, ImageUrl = row.Picture, Size = 24, VerticalAlignment = VerticalAlignment.Center };
        var name = Trimmed(row.BotName, "DvTextLabel");
        name.VerticalAlignment = VerticalAlignment.Center;
        Grid.SetColumn(avatar, line.ColumnDefinitions.Count);
        line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(name, line.ColumnDefinitions.Count);
        line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        line.Children.Add(avatar);
        line.Children.Add(name);
        return line;
    }

    private static TextBlock Wrapped(string text, string style)
    {
        var block = Styles.Text(text, style);
        block.TextWrapping = TextWrapping.Wrap;
        return block;
    }

    // What a person wrote is shown as text, cut to one line.
    private static TextBlock Trimmed(string text, string style)
    {
        var block = Styles.Text(text, style);
        block.TextWrapping = TextWrapping.NoWrap;
        block.TextTrimming = TextTrimming.CharacterEllipsis;
        return block;
    }

    // The state that takes the screen's place is made once for each state, so its button keeps the focus.
    private void ShowNotice()
    {
        var state = model.State switch
        {
            RoutinesPageState.Loading => "loading",
            RoutinesPageState.Failed => $"failed:{model.LoadProblem}",
            RoutinesPageState.Empty => $"empty:{model.SeesTheSpace}",
            _ => null,
        };

        if (state == noticeShown)
        {
            return;
        }

        noticeShown = state;
        notice.Shown(state is not null);
        notice.Content = model.State switch
        {
            RoutinesPageState.Loading => PageParts.Waiting(RoutinesPageViewModel.Loading),
            RoutinesPageState.Failed => Failed(),
            RoutinesPageState.Empty => Empty(),
            _ => null,
        };
    }

    private EmptyState Failed()
    {
        var failed = new EmptyState
        {
            Title = RoutinesPageViewModel.LoadFailedTitle,
            Cause = model.LoadProblem ?? string.Empty,
            ActionLabel = RoutinesPageViewModel.TryAgain,
        };
        failed.Action += async (_, _) => await model.Load();
        return failed;
    }

    private EmptyState Empty() =>
        new()
        {
            Title = model.EmptyTitleWords,
            Cause = model.EmptyCauseWords,
            ActionLabel = model.SeesTheSpace ? RoutinesPageViewModel.EmptyAction : string.Empty,
            ActionHref = model.SeesTheSpace ? Addresses.Bots : null,
        };

    #endregion
}
