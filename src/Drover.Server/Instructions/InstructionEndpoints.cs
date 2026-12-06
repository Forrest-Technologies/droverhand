namespace Drover.Server.Instructions;

/// <summary>
/// Instructions written once for every bot. A space's blocks and default style live under the space: every member
/// reads them, owners and admins change them. A person's output style lives on their account and follows them into
/// every space.
/// </summary>
public static class InstructionEndpoints
{
    #region Public Methods

    public static RouteGroupBuilder MapSpaceInstructionEndpoints(this RouteGroupBuilder space)
    {
        space.MapGet("/instructions", GetSpaceInstructions)
            .WithName("GetSpaceInstructions")
            .WithSummary("Gets the instructions the space adds to every bot, in order, and its default style.");
        space.MapPut("/instructions", SetSpaceInstructions)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("SetSpaceInstructions")
            .WithSummary("Replaces the space's instruction blocks and, when given, its default style.");
        return space;
    }

    public static IEndpointRouteBuilder MapOutputStyleEndpoints(this RouteGroupBuilder api)
    {
        var style = api.MapGroup("/account/style").RequireAuthorization();
        style.MapGet("/", GetOutputStyle)
            .WithName("GetOutputStyle")
            .WithSummary("Gets the signed-in person's output style. Empty text means none.");
        style.MapPut("/", SetOutputStyle)
            .WithBodyLimit(RequestLimits.Account)
            .WithName("SetOutputStyle")
            .WithSummary("Saves the signed-in person's output style for every bot that answers them. Empty text clears it.");
        return api;
    }

    #endregion

    #region Endpoints

    private static async Task<Results<Ok<SpaceInstructionsResponse>, NotFound>> GetSpaceInstructions(
        Guid spaceId,
        HttpContext context,
        InstructionService instructions) =>
        await instructions.GetSpaceInstructions(spaceId, context.RequestAborted) is { } found
            ? TypedResults.Ok(found)
            : TypedResults.NotFound();

    private static async Task<Results<Ok<SpaceInstructionsResponse>, NotFound, ProblemHttpResult>> SetSpaceInstructions(
        Guid spaceId,
        SetSpaceInstructionsRequest request,
        HttpContext context,
        InstructionService instructions)
    {
        var change = await instructions.SetSpaceInstructions(
            spaceId,
            request,
            AuditActor.Person(context.GetSpaceAccess().UserId),
            context.RequestAborted);

        return change switch
        {
            { Instructions: { } saved } => TypedResults.Ok(saved),
            { Problem: { } problem } => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.NotFound(),
        };
    }

    private static async Task<Ok<OutputStyleSetting>> GetOutputStyle(HttpContext context, InstructionService instructions) =>
        TypedResults.Ok(await instructions.GetOutputStyle(context.User.GetUserId(), context.RequestAborted));

    private static async Task<Results<NoContent, ProblemHttpResult>> SetOutputStyle(
        OutputStyleSetting setting,
        HttpContext context,
        InstructionService instructions) =>
        await instructions.SetOutputStyle(context.User.GetUserId(), setting.Text, context.RequestAborted) is { } problem
            ? TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest)
            : TypedResults.NoContent();

    #endregion
}
