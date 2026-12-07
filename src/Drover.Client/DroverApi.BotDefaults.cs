namespace Drover.Client;

/// <summary>A space's bot defaults: what a new bot starts with, and applying one to every bot.</summary>
public sealed partial class DroverApi
{
    #region Bot defaults

    public Task<SpaceBotDefaultsResponse> GetBotDefaults(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<SpaceBotDefaultsResponse>($"{Space(spaceId)}/bot-defaults", cancellationToken);

    public Task<SpaceBotDefaultsResponse> SetBotDefaults(Guid spaceId, SetBotDefaultsRequest request, CancellationToken cancellationToken = default) =>
        Send<SpaceBotDefaultsResponse>(HttpMethod.Put, $"{Space(spaceId)}/bot-defaults", request, cancellationToken);

    public Task<BotDefaultsPreview> PreviewBotDefaultsSave(Guid spaceId, BotDefaultsBody defaults, CancellationToken cancellationToken = default) =>
        Send<BotDefaultsPreview>(HttpMethod.Post, $"{Space(spaceId)}/bot-defaults/preview", defaults, cancellationToken);

    public Task<BotDefaultsPreview> PreviewBotDefaults(Guid spaceId, string setting, CancellationToken cancellationToken = default) =>
        Get<BotDefaultsPreview>($"{Space(spaceId)}/bot-defaults/apply/{Uri.EscapeDataString(setting)}", cancellationToken);

    public Task<IReadOnlyList<BotDefaultsChange>> ApplyBotDefaults(Guid spaceId, ApplyBotDefaultsRequest request, CancellationToken cancellationToken = default) =>
        Send<IReadOnlyList<BotDefaultsChange>>(HttpMethod.Post, $"{Space(spaceId)}/bot-defaults/apply", request, cancellationToken);

    #endregion
}
