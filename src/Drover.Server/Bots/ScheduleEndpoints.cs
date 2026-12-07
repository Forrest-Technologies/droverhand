namespace Drover.Server.Bots;

/// <summary>
/// Routines across a space's bots, under the tenant scope filter. A routine runs as the person who made it, with that
/// person's authority, so every member may list and turn off their own whatever their role: a person whose role was
/// lowered can still see and stop what runs as them. Changing, removing, or turning a routine back on stays on the
/// bot's routes, with owners and admins. Row-level security only separates spaces, so the service's owner filter is
/// the access check, and someone else's routine answers 404.
/// </summary>
/// <remarks>
/// A call routine's routes are here too. Its options and its secret sit on the bot's routes, for owners and admins.
/// Its address, <c>POST /api/calls/{routineKey}</c> with the secret in the <c>X-Drover-Secret</c> header, is called by
/// another system with no one signed in, so it sits outside the antiforgery filter, the space membership check, and
/// every tenant scope; <see cref="RoutineCalls"/> finds the routine and does the rest.
/// <list type="bullet">
/// <item>A call that started the routine is answered <c>202</c> with an empty body as soon as its run is queued. The
/// bot's reply is never returned.</item>
/// <item>Every refusal is <c>404</c> with an empty body, whatever its reason, so the address tells a stranger nothing.</item>
/// <item>Calls from one address are limited as sign-in attempts are, and one past the limit gets the same 404.</item>
/// <item>While calls are off, or when the declared length is past the limit, the call is refused before its body is
/// read. Otherwise the body is read before any tenant scope is opened, and no further than one 16 KiB read chunk past
/// the deployment's <c>MaxCallBodyBytes</c>, or <see cref="RoutineCalls.MaxBodyCeilingBytes"/> when that is lower, so "No
/// limit" still has an end. The server's own body limit does not apply, because its refusal would answer differently.</item>
/// </list>
/// </remarks>
public static class ScheduleEndpoints
{
    #region Private Fields

    private const int ReadChunkBytes = 16 * 1024;

    #endregion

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
            .WithSummary("Up to 30 routines of live bots, ordered by enabled status, next run and id. For owners and admins.");
        schedules.MapGet("/mine", ListMine)
            .WithName("ListMySchedules")
            .WithSummary("The routines that run as the caller, across the space's bots, leaving out those of removed bots.");
        schedules.MapPost("/mine/{scheduleId:guid}/turn-off", TurnOffMine)
            .WithName("TurnOffMySchedule")
            .WithSummary("Turns off a routine that runs as the caller. Another person's routine is not found.");
        return space;
    }

    /// <summary>A call routine's routes on a bot's group, which holds them to the space's owners and admins.</summary>
    public static RouteGroupBuilder MapRoutineCallRoutes(this RouteGroupBuilder bot)
    {
        bot.MapGet("/schedules/options", GetRoutineOptions)
            .WithName("GetBotRoutineOptions")
            .WithSummary("Whether a routine may be started by a call on this server, and the limits on a call.");
        bot.MapPost("/schedules/{scheduleId:guid}/call-secret", ReplaceCallSecret)
            .WithName("ReplaceBotScheduleCallSecret")
            .WithSummary("Gives a call routine a new secret, which ends the old one at once. The answer holds the new secret; it is never given again.");
        return bot;
    }

    /// <summary>The address another system calls to start a call routine.</summary>
    public static IEndpointRouteBuilder MapRoutineCalls(this IEndpointRouteBuilder app)
    {
        app.MapPost($"{RoutineCallPaths.Prefix}{{routineKey}}", Call)
            .AllowAnonymous()
            .RequireRateLimiting(SecurityServiceExtensions.RoutineCallRateLimit)
            .WithBodyLimit(long.MaxValue)
            .ExcludeFromDescription();
        return app;
    }

    #endregion

    #region Endpoints

    private static async Task<Results<Ok<SchedulePage>, ProblemHttpResult>> ListSpace(
        Guid? afterId,
        bool? afterEnabled,
        DateTimeOffset? afterNextRunAt,
        HttpContext context,
        ScheduleService schedules)
    {
        if (afterId.HasValue != afterEnabled.HasValue || (afterId is null && afterNextRunAt is not null))
        {
            return TypedResults.Problem(
                title: "A routine page cursor needs its id and enabled status.",
                statusCode: StatusCodes.Status400BadRequest);
        }

        var page = await schedules.ListSpaceSchedules(
            afterId, afterEnabled.GetValueOrDefault(), afterNextRunAt?.ToUniversalTime(), context.RequestAborted);
        var last = page.HasMore ? page.Schedules[^1].Schedule : null;
        return TypedResults.Ok(new SchedulePage(
            [.. page.Schedules.Select(schedule => schedule.ToResponse())],
            last is null ? null : new(last.Id, last.Enabled, last.NextRunAt)));
    }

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

    private static async Task<Results<Ok<BotScheduleResponse>, NotFound, ProblemHttpResult>> ReplaceCallSecret(
        Guid botId,
        Guid scheduleId,
        HttpContext context,
        ScheduleService schedules)
    {
        var change = await schedules.ReplaceCallSecret(botId, scheduleId, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status409Conflict);
        }

        NoStoreWhenSecret(context, change);
        return change.Schedule is null ? TypedResults.NotFound() : TypedResults.Ok(change.ToResponse());
    }

    private static async Task<Ok<RoutineOptionsResponse>> GetRoutineOptions(HttpContext context, PolicyService policies)
    {
        var limits = await policies.GetCalls(context.GetSpaceAccess().SpaceId, context.RequestAborted);
        return TypedResults.Ok(new RoutineOptionsResponse(
            policies.Deployment.AllowCallRoutines,
            limits.MaxBodyBytes == int.MaxValue ? null : limits.MaxBodyBytes,
            limits.MaxPerRoutinePerHour == int.MaxValue ? null : limits.MaxPerRoutinePerHour));
    }

    private static async Task<IResult> Call(
        string routineKey,
        HttpContext context,
        RoutineCalls calls,
        IOptions<DeploymentPolicyOptions> deployment)
    {
        context.Response.Headers.CacheControl = "no-store";
        var rules = deployment.Value.Rules;
        var maxBytes = Math.Min(rules.MaxCallBodyBytes, RoutineCalls.MaxBodyCeilingBytes);

        // Refused before a byte of the body is read: calls that are off, and a body that says it is too large.
        if (!rules.AllowCallRoutines || context.Request.ContentLength > maxBytes)
        {
            return Results.StatusCode(StatusCodes.Status404NotFound);
        }

        var secret = context.Request.Headers[RoutineCallPaths.SecretHeader] is { Count: 1 } header ? header[0] : null;
        var body = await ReadBody(context.Request, maxBytes, context.RequestAborted);
        var started = await calls.Receive(routineKey, secret, body, context.RequestAborted);
        return started ? Results.StatusCode(StatusCodes.Status202Accepted) : Results.StatusCode(StatusCodes.Status404NotFound);
    }

    #endregion

    #region Answers That Hold A Secret

    /// <summary>An answer that holds a call routine's secret is not kept by anything between here and the person.</summary>
    internal static void NoStoreWhenSecret(HttpContext context, ScheduleChange change)
    {
        if (change.CallSecret is not null)
        {
            context.Response.Headers.CacheControl = "no-store";
        }
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The body as text, read no further than one 16 KiB read chunk past <paramref name="maxBytes"/>. A longer body is marked too
    /// large and its text is not kept. Bytes that are not UTF-8 become replacement characters: the body is only text.
    /// </summary>
    private static async Task<CallBody> ReadBody(HttpRequest request, int maxBytes, CancellationToken cancellationToken)
    {
        using var kept = new MemoryStream();
        var buffer = new byte[ReadChunkBytes];

        int read;

        while ((read = await request.Body.ReadAsync(buffer, cancellationToken)) > 0)
        {
            if (kept.Length + read > maxBytes)
            {
                return new CallBody(string.Empty, kept.Length + read, TooLarge: true);
            }

            await kept.WriteAsync(buffer.AsMemory(0, read), cancellationToken);
        }

        return new CallBody(Encoding.UTF8.GetString(kept.GetBuffer(), 0, (int)kept.Length), kept.Length, TooLarge: false);
    }

    #endregion
}
