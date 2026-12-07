namespace Drover.Presentation.ViewModels.Chat;

/// <summary>The chat status bar preference and recent model choices for this app session.</summary>
public sealed class ConversationDisplaySettings(IDeviceSettings device, ILogger<ConversationDisplaySettings> logger)
    : ObservableObject
{
    #region Private Fields

    public const string StatusBarKey = "drover.conversation.status-line";

    public const string StatusBarLabel = "Show conversation status bar";

    private const string MessageTimesKey = "drover.conversation.message-times";

    private const int RecentLimit = 5;

    private bool? showStatusBar;

    private MessageTimeFormat? messageTimes;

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

    public MessageTimeFormat MessageTimes
    {
        get => messageTimes ??= LoadMessageTimes();
        set
        {
            if (value == MessageTimes)
            {
                return;
            }

            messageTimes = value;
            try
            {
                device.Write(MessageTimesKey, value.ToString());
            }
            catch (InvalidOperationException exception)
            {
                logger.LogWarning(exception, "The message timestamp format could not be saved");
            }

            OnPropertyChanged();
        }
    }

    #endregion

    #region Public Methods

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

    private MessageTimeFormat LoadMessageTimes()
    {
        try
        {
            return device.Read(MessageTimesKey) switch
            {
                nameof(MessageTimeFormat.TwentyFourHour) => MessageTimeFormat.TwentyFourHour,
                nameof(MessageTimeFormat.Relative) => MessageTimeFormat.Relative,
                _ => MessageTimeFormat.TwelveHour,
            };
        }
        catch (InvalidOperationException exception)
        {
            logger.LogWarning(exception, "The message timestamp format could not be read");
            return MessageTimeFormat.TwelveHour;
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
