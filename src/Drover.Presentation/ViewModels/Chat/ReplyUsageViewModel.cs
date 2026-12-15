namespace Drover.Presentation.ViewModels.Chat;

/// <summary>
/// What a finished reply used, behind the reply's one action "Usage for this reply" and behind the status line under
/// the composer: the model that wrote it and, once read, the tokens and the cost, shown in a popover. The status
/// line reads the newest reply's once, when it first shows that reply (<see cref="ConversationStatusViewModel"/>); a
/// reply's detail action shares its request with optional metrics on visible messages.
/// </summary>
public sealed partial class ReplyUsageViewModel(Guid runId, Func<Guid, Task<RunUsageDetail>> load, ILogger logger, string? model = null)
    : ObservableObject
{
    #region Private Fields

    private Task? reading;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(Lines), nameof(IsAdding))]
    private bool open;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(Lines), nameof(IsAdding))]
    private RunUsageDetail? detail;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(Lines), nameof(IsAdding))]
    private string? problem;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(WrittenBy))]
    private string? model = model;

    #endregion

    #region Properties

    /// <summary>The name of the action on a reply, and the title of what it opens.</summary>
    public static string Label => "Usage for this reply";

    /// <summary>Shown while the server loads the usage.</summary>
    public static string Adding => "Loading usage.";

    public bool IsAdding => Open && Problem is null && Detail is null;

    /// <summary>The model that wrote the reply, in words, when the server kept it.</summary>
    public string? WrittenBy => Model is null ? null : $"Model: {Model}";

    /// <summary>The one or two lines that say what the reply used, once it is known.</summary>
    public IReadOnlyList<string> Lines => Open && Problem is null && Detail is { } read ? UsageWords.Reply(read) : [];

    #endregion

    #region Public Methods

    [RelayCommand]
    public async Task Toggle()
    {
        Open = !Open;

        if (Open && Detail is null)
        {
            await Read();
        }
    }

    [RelayCommand]
    public Task Read() => reading is { IsCompleted: false } pending ? pending : reading = ReadDetail();

    /// <summary>Short labels and exact counts. Partial totals belong in the detail view with their explanation.</summary>
    public static string Metrics(RunUsageDetail usage)
    {
        var figure = usage.Tree ?? usage.Own;
        List<string> parts =
        [
            $"In\u00a0{UsageWords.Tokens(figure.InputTokens)}",
            $"Out\u00a0{UsageWords.Tokens(figure.OutputTokens)}",
        ];
        if (Rate(usage) is { } rate)
        {
            parts.Add($"{rate}\u00a0tok/s");
        }

        if (Price(usage, figure) is { } price)
        {
            parts.Add(price);
        }

        return string.Join("\u2003", parts);
    }

    public static string MetricsName(RunUsageDetail usage)
    {
        var figure = usage.Tree ?? usage.Own;
        var label = $"{UsageWords.Tokens(figure.InputTokens)} tokens in, {UsageWords.Tokens(figure.OutputTokens)} out";
        if (Rate(usage) is { } rate)
        {
            label = $"{label}, {rate} output tokens per second across this bot's model calls";
        }

        return Price(usage, figure) is { } price ? $"{label}, cost {price}" : label;
    }

    #endregion

    #region Private Methods

    private static string? Rate(RunUsageDetail usage) => usage.OutputTokensPerSecond switch
    {
        > 0 and < 0.1 => "<0.1",
        > 0 and < double.PositiveInfinity => usage.OutputTokensPerSecond.Value.ToString("0.#", CultureInfo.InvariantCulture),
        _ => null,
    };

    private static string? Price(RunUsageDetail usage, UsageFigure figure)
    {
        if (figure.Cost is not { } cost || UsageWords.LeftOut(figure) is not null)
        {
            return null;
        }

        var unit = usage.Currency is "USD" ? "$" : $"{usage.Currency}\u00a0";
        return cost is > 0 and < 0.0001m
            ? $"<{unit}0.0001"
            : $"{unit}{cost.ToString("#,0.00##", CultureInfo.InvariantCulture)}";
    }

    private async Task ReadDetail()
    {
        Problem = null;

        try
        {
            Detail = await load(runId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "Could not read what run {RunId} used", runId);
            Problem = $"DroverHand could not load usage. {Failures.Sentence(exception)}";
        }
    }

    #endregion
}
