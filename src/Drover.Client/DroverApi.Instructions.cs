namespace Drover.Client;

/// <summary>Instructions written once for every bot: a space's blocks and default style, and the person's own style.</summary>
public sealed partial class DroverApi
{
    #region Instructions

    public Task<SpaceInstructionsResponse> GetSpaceInstructions(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<SpaceInstructionsResponse>($"{Space(spaceId)}/instructions", cancellationToken);

    public Task<SpaceInstructionsResponse> SetSpaceInstructions(
        Guid spaceId,
        SetSpaceInstructionsRequest request,
        CancellationToken cancellationToken = default) =>
        Send<SpaceInstructionsResponse>(HttpMethod.Put, $"{Space(spaceId)}/instructions", request, cancellationToken);

    public Task<OutputStyleSetting> GetOutputStyle(CancellationToken cancellationToken = default) =>
        Get<OutputStyleSetting>("api/account/style", cancellationToken);

    public Task SetOutputStyle(OutputStyleSetting setting, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Put, "api/account/style", setting, cancellationToken);

    #endregion
}
