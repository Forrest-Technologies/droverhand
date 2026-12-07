namespace Drover.Client;

public sealed partial class DroverApi
{
    #region Public Methods

    public Task<BotInitiativeResponse> GetBotInitiative(
        Guid spaceId,
        Guid botId,
        string timeZone,
        CancellationToken cancellationToken = default) =>
        Get<BotInitiativeResponse>($"{Space(spaceId)}/bots/{botId}/initiative?zone={Uri.EscapeDataString(timeZone)}", cancellationToken);

    public Task<BotInitiativeResponse> SetBotInitiative(
        Guid spaceId,
        Guid botId,
        UpdateInitiativeRequest request,
        CancellationToken cancellationToken = default) =>
        Send<BotInitiativeResponse>(HttpMethod.Put, $"{Space(spaceId)}/bots/{botId}/initiative", request, cancellationToken);

    public Task<BotInitiativeResponse> PauseBotInitiative(
        Guid spaceId,
        Guid botId,
        PauseInitiativeRequest request,
        CancellationToken cancellationToken = default) =>
        Send<BotInitiativeResponse>(HttpMethod.Put, $"{Space(spaceId)}/bots/{botId}/initiative/pause", request, cancellationToken);

    public Task<List<PlanEntryBody>> GetBotPlan(
        Guid spaceId,
        Guid botId,
        CancellationToken cancellationToken = default) =>
        Get<List<PlanEntryBody>>($"{Space(spaceId)}/bots/{botId}/plan", cancellationToken);

    public Task<PlanEntryBody> AddPlanEntry(
        Guid spaceId,
        Guid botId,
        AddPlanEntryRequest request,
        CancellationToken cancellationToken = default) =>
        Post<PlanEntryBody>($"{Space(spaceId)}/bots/{botId}/plan", request, cancellationToken);

    public Task<PlanEntryBody> ChangePlanEntry(
        Guid spaceId,
        Guid botId,
        Guid entryId,
        ChangePlanEntryRequest request,
        CancellationToken cancellationToken = default) =>
        Send<PlanEntryBody>(HttpMethod.Put, $"{Space(spaceId)}/bots/{botId}/plan/{entryId}", request, cancellationToken);

    public Task RemovePlanEntry(
        Guid spaceId,
        Guid botId,
        Guid entryId,
        CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Delete, $"{Space(spaceId)}/bots/{botId}/plan/{entryId}", cancellationToken);

    #endregion
}
