namespace Drover.Client;

/// <summary>A space's approval level: which calls on a tool granted Ask still need a person, for every bot.</summary>
public sealed partial class DroverApi
{
    #region Approvals

    public Task<SpaceApprovalsResponse> GetSpaceApprovals(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<SpaceApprovalsResponse>($"{Space(spaceId)}/approvals", cancellationToken);

    public Task<SpaceApprovalsResponse> SetSpaceApprovals(
        Guid spaceId,
        SetSpaceApprovalsRequest request,
        CancellationToken cancellationToken = default) =>
        Send<SpaceApprovalsResponse>(HttpMethod.Put, $"{Space(spaceId)}/approvals", request, cancellationToken);

    #endregion
}
