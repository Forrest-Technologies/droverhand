namespace Drover.Server.Spaces;

/// <summary>
/// A space's approval level, under the space: every member reads it, owners and admins change it. The service checks
/// the level against the deployment; the role is checked here, never by a client.
/// </summary>
public static class ApprovalEndpoints
{
    #region Public Methods

    public static RouteGroupBuilder MapSpaceApprovalEndpoints(this RouteGroupBuilder space)
    {
        space.MapGet("/approvals", GetApprovals)
            .WithName("GetSpaceApprovals")
            .WithSummary("Gets the space's approval level, whether bots may choose a looser one, and the levels this server allows.");
        space.MapPut("/approvals", SetApprovals)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("SetSpaceApprovals")
            .WithSummary("Sets the space's approval level and whether bots may choose a looser one.");
        return space;
    }

    #endregion

    #region Endpoints

    private static async Task<Results<Ok<SpaceApprovalsResponse>, NotFound>> GetApprovals(
        Guid spaceId,
        HttpContext context,
        ApprovalLevelService approvals) =>
        await approvals.Get(spaceId, context.RequestAborted) is { } found
            ? TypedResults.Ok(found)
            : TypedResults.NotFound();

    private static async Task<Results<Ok<SpaceApprovalsResponse>, NotFound, ProblemHttpResult>> SetApprovals(
        Guid spaceId,
        SetSpaceApprovalsRequest request,
        HttpContext context,
        ApprovalLevelService approvals)
    {
        var change = await approvals.Set(spaceId, request, AuditActor.Person(context.GetSpaceAccess().UserId), context.RequestAborted);

        return change switch
        {
            { Approvals: { } saved } => TypedResults.Ok(saved),
            { Problem: { } problem } => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.NotFound(),
        };
    }

    #endregion
}
