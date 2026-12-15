namespace Drover.Presentation.ViewModels.Chat;

public enum BusySend
{
    Queue,
    Steer,
}

public enum ChatLayout
{
    Theme,
    Bubbles,
    Document,
}


public enum ChatWidth
{
    Standard,
    Wide,
    Full,
}


public enum ReplyScroll
{
    PauseAtStart,
    FollowLatest,
}


/// <summary>Device chat preferences and the current session's recent model choices.</summary>
public sealed class ConversationDisplaySettings(
    IDeviceSettings device,
    ILogger<ConversationDisplaySettings> logger,
    SessionState? session = null)
    : ObservableObject
{
    #region Private Fields

    public const string StatusBarKey = "drover.conversation.status-line";

    public const string StatusBarLabel = "Show conversation status bar";

    private const string ReplyMetricsKey = "drover.conversation.reply-metrics";

    private const string MessageTimesKey = "drover.conversation.message-times";

    private const string LayoutKey = "drover.conversation.layout";

    private const string WidthKey = "drover.conversation.width";

    private const string ScrollKey = "drover.conversation.reply-scroll";

    private const string BusyKey = "drover.conversation.busy-send";

    private const string ShortcutKey = "drover.conversation.send-shortcut";

    private const int RecentLimit = 5;

    private bool? showStatusBar;

    private bool? showReplyMetrics;

    private MessageTimeFormat? messageTimes;

    private ChatLayout? layout;

    private ChatWidth? width;

    private ReplyScroll? scrolling;

    private BusySend? busySend;

    private Guid? busyUser;

    private SendShortcut? sendShortcut;

    private readonly Dictionary<(Guid User, Guid Connection), IReadOnlyList<string>> recent = [];

    private readonly Dictionary<Guid, IReadOnlyList<(Guid Connection, string Model)>> recentAcrossConnections = [];

    #endregion

    #region Properties

    public bool ShowStatusBar
    {
        get => showStatusBar ??= LoadStatusBar();
        set
        {
            if (value != ShowStatusBar)
            {
                showStatusBar = value;
                try
                {
                    device.Write(StatusBarKey, value ? "on" : "off");
                }
                catch (InvalidOperationException exception)
                {
                    logger.LogWarning(exception, "The conversation status bar preference could not be saved");
                }

                OnPropertyChanged();
            }
        }
    }

    public bool ShowReplyMetrics
    {
        get => showReplyMetrics ??= LoadReplyMetrics();
        set
        {
            if (value != ShowReplyMetrics)
            {
                showReplyMetrics = value;
                try
                {
                    device.Write(ReplyMetricsKey, value ? "on" : "off");
                }
                catch (InvalidOperationException exception)
                {
                    logger.LogWarning(exception, "The reply usage preference could not be saved");
                }

                OnPropertyChanged();
            }
        }
    }

    public MessageTimeFormat MessageTimes
    {
        get => messageTimes ??= ReadChoice<MessageTimeFormat>(MessageTimesKey);
        set => SaveChoice(ref messageTimes, MessageTimes, value, MessageTimesKey, nameof(MessageTimes));
    }

    public ChatLayout Layout
    {
        get => layout ??= ReadChoice<ChatLayout>(LayoutKey);
        set => SaveChoice(ref layout, Layout, value, LayoutKey, nameof(Layout));
    }

    public ChatWidth Width
    {
        get => width ??= ReadChoice<ChatWidth>(WidthKey);
        set => SaveChoice(ref width, Width, value, WidthKey, nameof(Width));
    }

    public ReplyScroll Scrolling
    {
        get => scrolling ??= ReadChoice<ReplyScroll>(ScrollKey);
        set => SaveChoice(ref scrolling, Scrolling, value, ScrollKey, nameof(Scrolling));
    }

    private string BusyStorageKey => busyUser is { } user ? $"{BusyKey}.{user}" : BusyKey;

    public BusySend WhileWorking
    {
        get
        {
            if (busyUser != session?.Current?.UserId)
            {
                busyUser = session?.Current?.UserId;
                busySend = null;
            }

            return busySend ??= ReadChoice<BusySend>(BusyStorageKey);
        }
        set => SaveChoice(ref busySend, WhileWorking, value, BusyStorageKey, nameof(WhileWorking));
    }

    public SendShortcut SendShortcut
    {
        get => sendShortcut ??= ReadChoice<SendShortcut>(ShortcutKey);
        set => SaveChoice(ref sendShortcut, SendShortcut, value, ShortcutKey, nameof(SendShortcut));
    }

    #endregion

    #region Public Methods

    public ConversationStyle StyleFor(ConversationStyle theme) => Layout switch
    {
        ChatLayout.Bubbles => ConversationStyle.Bubbles,
        ChatLayout.Document => ConversationStyle.Document,
        _ => theme,
    };

    public IReadOnlyList<string> Recent(Guid user, Guid connection) => recent.GetValueOrDefault((user, connection)) ?? [];

    /// <summary>Recent choices that are still offered, with legacy choices assigned to the bot's connection.</summary>
    public IReadOnlyList<ModelOption> Recent(
        Guid user,
        Guid botConnection,
        IReadOnlyList<ModelOption> offered) =>
        [.. recentAcrossConnections.GetValueOrDefault(user, [])
            .Select(recent => offered.FirstOrDefault(option => option.Value == recent.Model
                && (option.ConnectionId ?? botConnection) == recent.Connection))
            .OfType<ModelOption>()];

    public void Remember(Guid user, Guid connection, string model)
    {
        recent[(user, connection)] = [model, .. Recent(user, connection).Where(value => value != model).Take(RecentLimit - 1)];
        recentAcrossConnections[user] =
        [
            (connection, model),
            .. recentAcrossConnections.GetValueOrDefault(user, [])
                .Where(value => value != (connection, model))
                .Take(RecentLimit - 1),
        ];
    }

    #endregion

    #region Private Methods

    private T ReadChoice<T>(string key) where T : struct, Enum
    {
        try
        {
            var stored = device.Read(key);
            return Enum.TryParse<T>(stored, out var choice) && Enum.GetName(choice) == stored ? choice : default;
        }
        catch (InvalidOperationException exception)
        {
            logger.LogWarning(exception, "Could not read chat preference {Key}", key);
            return default;
        }
    }

    private void SaveChoice<T>(ref T? field, T current, T value, string key, string property) where T : struct, Enum
    {
        if (current.Equals(value) || !Enum.IsDefined(value))
        {
            return;
        }

        field = value;
        try
        {
            device.Write(key, value.ToString());
        }
        catch (InvalidOperationException exception)
        {
            logger.LogWarning(exception, "Could not save chat preference {Key}", key);
        }

        OnPropertyChanged(property);
    }

    private bool LoadReplyMetrics()
    {
        try
        {
            return device.Read(ReplyMetricsKey) is "on";
        }
        catch (InvalidOperationException exception)
        {
            logger.LogWarning(exception, "The reply usage preference could not be read");
            return false;
        }
    }

    private bool LoadStatusBar()
    {
        try
        {
            return device.Read(StatusBarKey) is not "off";
        }
        catch (InvalidOperationException exception)
        {
            logger.LogWarning(exception, "The conversation status bar preference could not be read");
            return true;
        }
    }

    #endregion
}
