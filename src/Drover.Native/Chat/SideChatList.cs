namespace Drover.Native.Chat;

/// <summary>
/// The side chats with a bot, newest first: each a link to its conversation, with the bot's head lit while it
/// works there and a word for what the side chat has for the person.
/// </summary>
public sealed class SideChatList : Grid
{
    #region Private Fields

    private readonly StackPanel list = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly ListWindow<SideChatItem> window = new(chat => chat.Id.ToString())
    {
        Page = 30,
        Step = 30,
        Most = 90,
    };

    private readonly PlainButton more = PagingButton("More side chats");

    private readonly PlainButton newer = PagingButton("Newer side chats");

    private readonly TextBlock problem = Styles.Text(null, "DvTextCaption");

    private int askedAtCount = -1;

    #endregion

    #region Constructors

    public SideChatList()
    {
        this.WhenShownOrRethemed(() => problem.Foreground = Tokens.Brush(this, "DvDanger"));
        problem.TextWrapping = TextWrapping.Wrap;
        problem.HorizontalAlignment = HorizontalAlignment.Stretch;
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        var zone = new ArrowKeyZone { Items = list };
        SetRow(zone, 1);
        SetRow(more, 2);
        SetRow(problem, 3);
        Children.Add(newer);
        Children.Add(zone);
        Children.Add(more);
        Children.Add(problem);
        newer.Click += (_, _) => Newer();
        more.Click += (_, _) => More();
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty ChatsProperty =
        Dp.Register<SideChatList, IReadOnlyList<SideChatItem>>(nameof(Chats), [], chats => chats.Show());

    public static readonly DependencyProperty SelectedIdProperty =
        Dp.Register<SideChatList, Guid?>(nameof(SelectedId), null, chats => chats.Show());

    public static readonly DependencyProperty HasMoreProperty =
        Dp.Register<SideChatList, bool>(nameof(HasMore), false, chats => chats.Show());

    public static readonly DependencyProperty LoadingMoreProperty =
        Dp.Register<SideChatList, bool>(nameof(LoadingMore), false, chats => chats.Show());

    public static readonly DependencyProperty ProblemProperty =
        Dp.Register<SideChatList, string?>(nameof(Problem), null, chats => chats.Show());

    public IReadOnlyList<SideChatItem> Chats
    {
        get => (IReadOnlyList<SideChatItem>)GetValue(ChatsProperty);
        set => SetValue(ChatsProperty, value);
    }

    public Guid? SelectedId
    {
        get => (Guid?)GetValue(SelectedIdProperty);
        set => SetValue(SelectedIdProperty, value);
    }

    public bool HasMore
    {
        get => (bool)GetValue(HasMoreProperty);
        set => SetValue(HasMoreProperty, value);
    }

    public bool LoadingMore
    {
        get => (bool)GetValue(LoadingMoreProperty);
        set => SetValue(LoadingMoreProperty, value);
    }

    public string? Problem
    {
        get => (string?)GetValue(ProblemProperty);
        set => SetValue(ProblemProperty, value);
    }

    #endregion

    #region Events

    public event Action<Guid>? DeleteRequested;

    public event Action? LoadMoreRequested;

    #endregion

    #region Private Methods

    private static PlainButton PagingButton(string label) => new()
    {
        Content = label,
        FontSize = Tokens.Number("DvText13"),
        HorizontalAlignment = HorizontalAlignment.Left,
        Ink = "DvText2",
        Padding = Tokens.Space("DvSpace3", "DvSpace1"),
    };

    // A row is kept for as long as its side chat is listed, so the focus stays on it while the list changes around it.
    private void Show()
    {
        var reverse = Chats.Reverse().ToList();
        window.Show(reverse);

        if (askedAtCount >= 0 && Chats.Count > askedAtCount)
        {
            window.ShowEarlier();
            askedAtCount = -1;
        }
        else if (!LoadingMore)
        {
            askedAtCount = -1;
        }

        var kept = list.Children.OfType<Grid>()
            .Where(row => row.Tag is Guid)
            .ToDictionary(row => (Guid)row.Tag);
        var shown = window.Shown.Reverse().ToList();
        var sameRows = list.Children.OfType<Grid>()
            .Select(row => (Guid)row.Tag)
            .SequenceEqual(shown.Select(chat => chat.Id));

        if (!sameRows)
        {
            list.Children.Clear();
        }

        foreach (var chat in shown)
        {
            var row = kept.GetValueOrDefault(chat.Id) ?? new Grid { Tag = chat.Id };
            Describe(row, chat);
            if (!sameRows)
            {
                list.Children.Add(row);
            }
        }

        newer.Shown(window.Later > 0);
        more.Content = LoadingMore
            ? Chats.Count == 0 ? "Loading side chats" : "Loading older side chats"
            : string.IsNullOrWhiteSpace(Problem) ? "Older side chats" : "Try again";
        more.IsEnabled = !LoadingMore;
        more.Shown(LoadingMore || window.Earlier > 0 || HasMore || !string.IsNullOrWhiteSpace(Problem));
        problem.Text = Problem;
        problem.Shown(!string.IsNullOrWhiteSpace(Problem));
    }

    private void Describe(Grid row, SideChatItem chat)
    {
        var link = row.Children.OfType<FacetLink>().SingleOrDefault() ?? new FacetLink { Tag = chat.Id };
        var remove = row.Children.OfType<IconButton>().SingleOrDefault();
        var avatar = new Avatar
        {
            BotName = chat.BotName,
            Hue = chat.BotHue,
            ImageUrl = chat.Picture,
            Size = (int)Tokens.Number("DvAvatar24"),
            State = chat.Working ? AvatarState.Thinking : AvatarState.Rest,
            VerticalAlignment = VerticalAlignment.Center,
        };
        var title = new TextBlock
        {
            Text = chat.Title,
            TextWrapping = TextWrapping.Wrap,
            MaxLines = 2,
            TextTrimming = TextTrimming.CharacterEllipsis,
        };
        var attention = new AttentionNote { Attention = chat.Attention, HorizontalAlignment = HorizontalAlignment.Left };
        var words = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Children = { title, attention } };
        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        content.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        SetColumn(words, 1);
        content.Children.Add(avatar);
        content.Children.Add(words);

        var selected = chat.Id == SelectedId;
        link.Content = content;
        link.Address = chat.Href;
        link.Padding = Tokens.Space("DvSpace2", "DvSpace1");
        link.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary[selected ? "DvWeightLabel" : "DvWeightBody"];
        AutomationProperties.SetName(link, AttentionWords.Announce(chat.Title, chat.Attention));
        ArrowKeyZone.SetIsItem(link, true);
        link.ShowCurrent(selected);
        link.Refresh();

        if (!row.Children.Contains(link))
        {
            row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            row.Children.Add(link);
        }

        if (chat.CanDelete)
        {
            remove ??= DeleteButton(chat.Title);
            remove.Tag = chat.Id;
            remove.Label = $"Delete {chat.Title}";
            SetColumn(remove, 1);
            if (!row.Children.Contains(remove))
            {
                row.Children.Add(remove);
            }
        }
        else if (remove is not null)
        {
            row.Children.Remove(remove);
        }
    }

    private IconButton DeleteButton(string title)
    {
        var remove = new IconButton { Icon = IconName.Remove, Label = $"Delete {title}" };
        remove.Click += (sender, _) => DeleteRequested?.Invoke((Guid)((IconButton)sender).Tag);
        return remove;
    }

    private void More()
    {
        if (window.ShowEarlier())
        {
            Show();
            return;
        }

        if ((HasMore || !string.IsNullOrWhiteSpace(Problem)) && !LoadingMore)
        {
            askedAtCount = Chats.Count;
            LoadMoreRequested?.Invoke();
        }
    }

    private void Newer()
    {
        if (window.ShowLater())
        {
            Show();
        }
    }

    #endregion
}
