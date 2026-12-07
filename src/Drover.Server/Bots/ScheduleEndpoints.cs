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

    /// <summary>The time zones a routine may be set to. They are the server's, the same for every signed-in person, so they sit outside any space.</summary>
    public static IEndpointRouteBuilder MapTimeZones(this RouteGroupBuilder api)
    {
        api.MapGet("/time-zones", ListTimeZones)
            .RequireAuthorization()
            .WithName("ListTimeZones")
            .WithSummary("The time zones the server knows, by name with their offset from UTC now, ordered by name.");
        return api;
    }

    public static IEndpointRouteBuilder MapScheduleEndpoints(this RouteGroupBuilder space)
    {
        var schedules = space.MapGroup("/schedules").AddEndpointFilter<TenantScopeFilter>();
        schedules.MapGet("/", ListSpace)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("ListSpaceSchedules")
            .WithSummary("Every routine of every bot of the space, leaving out removed bots: on first, then by next run, then by id. For owners and admins.");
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

    private static async Task<Ok<List<BotScheduleResponse>>> ListSpace(HttpContext context, ScheduleService schedules) =>
        TypedResults.Ok((await schedules.ListSpaceSchedules(context.RequestAborted))
            .Select(schedule => schedule.ToResponse())
            .ToList());

    private static Ok<List<TimeZoneChoice>> ListTimeZones(TimeProvider time) =>
        TypedResults.Ok(ScheduleTimeZones.List(time.GetUtcNow()).Select(zone => new TimeZoneChoice(zone.Id, zone.OffsetMinutes)).ToList());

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
