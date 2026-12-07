namespace Drover.Presentation.ViewModels.Bots;

public enum BotInitiativePageState
{
    Loading,
    Ready,
    Failed,
    Missing,
}


/// <summary>The person-facing initiative page for one bot.</summary>
public sealed class BotInitiativePageViewModel(
    DroverApi api,
    SessionState session,
    ILogger<BotInitiativePageViewModel> logger) : ObservableObject
{
    #region Properties

    public Guid BotId { get; private set; }

    public BotSummary? Bot { get; private set; }

    public string? Problem { get; private set; }

    public BotInitiativePageState State { get; private set; } = BotInitiativePageState.Loading;

    public string Title => Bot is { } bot ? $"Initiative for {bot.Name} · DroverHand" : "Initiative · DroverHand";

    public string Heading => Bot is { } bot ? $"Initiative for {bot.Name}" : "Initiative";

    public string BackAddress => Bot is { } bot ? Addresses.Talk(bot.Id) : Addresses.Bots;

    private Guid SpaceId =>
        session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    #endregion

    #region Public Methods

    public async Task Open(Guid botId)
    {
        BotId = botId;
        State = BotInitiativePageState.Loading;
        Problem = null;
        Changed();

        if (await session.Load() is null)
        {
            return;
        }

        await Load();
    }

    public async Task Load()
    {
        State = BotInitiativePageState.Loading;
        Problem = null;
        Changed();
        try
        {
            Bot = await api.GetBot(SpaceId, BotId);
            State = BotInitiativePageState.Ready;
        }
        catch (DroverApiException exception) when (exception.StatusCode is HttpStatusCode.NotFound)
        {
            logger.LogInformation(exception, "Bot {BotId} was not found for its initiative page", BotId);
            Bot = null;
            State = BotInitiativePageState.Missing;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the initiative page");
            Problem = Failures.Sentence(exception);
            State = BotInitiativePageState.Failed;
        }

        Changed();
    }

    #endregion

    #region Private Methods

    private void Changed() => OnPropertyChanged(string.Empty);

    #endregion
}
