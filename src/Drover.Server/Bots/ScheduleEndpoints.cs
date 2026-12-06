namespace Drover.Server.Bots;

/// <summary>
/// Routines across a space's bots, under the tenant scope filter. A routine runs as the person who made it, with that
/// person's authority, so every member may list and turn off their own whatever their role: a person whose role was
/// lowered can still see and stop what runs as them. Changing, removing, or turning a routine back on stays on the
/// bot's routes, with owners and admins. Row-level security only separates spaces, so the service's owner filter is
/// the access check, and someone else's routine answers 404.
/// </summary>
public static class ScheduleEndpoints
{
    #region Public Methods

    public static IEndpointRouteBuilder MapScheduleEndpoints(this RouteGroupBuilder space)
    {
        var schedules = space.MapGroup("/schedules").AddEndpointFilter<TenantScopeFilter>();
        schedules.MapGet("/mine", ListMine)
            .WithName("ListMySchedules")
            .WithSummary("The routines that run as the caller, across the space's bots, leaving out those of removed bots.");
        schedules.MapPost("/mine/{scheduleId:guid}/turn-off", TurnOffMine)
            .WithName("TurnOffMySchedule")
            .WithSummary("Turns off a routine that runs as the caller. Another person's routine is not found.");
        return space;
    }

    #endregion

    #region Endpoints

    private static async Task<Ok<List<BotScheduleResponse>>> ListMine(HttpContext context, ScheduleService schedules) =>
        TypedResults.Ok((await schedules.ListMine(context.GetSpaceAccess().UserId, context.RequestAborted))
            .Select(schedule => schedule.ToResponse())
            .ToList());

    private static async Task<Results<Ok<BotScheduleResponse>, NotFound>> TurnOffMine(Guid scheduleId, HttpContext context, ScheduleService schedules)
    {
        var change = await schedules.TurnOffMine(scheduleId, context.GetSpaceAccess().UserId, context.RequestAborted);
        return change.Schedule is null ? TypedResults.NotFound() : TypedResults.Ok(change.ToResponse());
    }

    #endregion
}
