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
        var tokens = $"In\u00a0{UsageWords.Tokens(figure.InputTokens)}   Out\u00a0{UsageWords.Tokens(figure.OutputTokens)}";
        return figure.Cost is { } cost && UsageWords.LeftOut(figure) is null
            ? $"{tokens}   {UsageWords.Money(cost, usage.Currency)}"
            : tokens;
    }

    #endregion

    #region Private Methods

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
