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
            .WithSummary("Every routine of the space's live bots, in next-run order. For owners and admins.");
        schedules.MapGet("/page", ListSpacePage)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("ListSpaceSchedulePage")
            .WithSummary("Up to 30 routines in id order. Pass the next cursor as after. For owners and admins.");
        schedules.MapPut("/call-limit", SetSpaceCallLimit)
            .RequireSpaceRole(MembershipRole.Admin, hideFromOtherMembers: true)
            .WithName("SetSpaceRoutineCallLimit");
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
        var routines = bot.MapGroup("/schedules").RequireSpaceRole(MembershipRole.Admin, hideFromOtherMembers: true);
        routines.MapGet("/options", GetRoutineOptions)
            .WithName("GetBotRoutineOptions")
            .WithSummary("Whether a routine may be started by a call on this server, and the limits on a call.");
        routines.MapPut("/{scheduleId:guid}/accepting-calls", SetAcceptingCalls)
            .WithName("SetScheduleAcceptingCalls");
        routines.MapGet("/{scheduleId:guid}/deliveries", ListDeliveries)
            .WithName("ListScheduleDeliveries");
        routines.MapPost("/{scheduleId:guid}/call-secret", ReplaceCallSecret)
            .WithName("ReplaceBotScheduleCallSecret")
            .WithSummary("Gives a call routine a new secret, which ends the old one at once. The answer holds the new secret; it is never given again.");
        routines.MapPost("/{scheduleId:guid}/email-address", ReplaceEmailAddress)
            .WithName("ReplaceBotScheduleEmailAddress")
            .WithSummary("Gives an email routine a new address, which ends the old one at once. The answer holds the new address; it is never given again.");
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

    private static async Task<Ok<List<BotScheduleResponse>>> ListSpace(
        HttpContext context, ScheduleService schedules) =>
        TypedResults.Ok((await schedules.ListSpaceSchedules(context.RequestAborted))
            .Select(schedule => HideCallSetup(schedule.ToResponse(), context.GetSpaceAccess().Role))
            .ToList());

    private static async Task<Ok<SchedulePage>> ListSpacePage(
        Guid? after, HttpContext context, ScheduleService schedules)
    {
        var page = await schedules.ListSpaceSchedulePage(after, context.RequestAborted);
        return TypedResults.Ok(new SchedulePage(
            [.. page.Schedules.Select(schedule => schedule.ToResponse())],
            page.HasMore ? page.Schedules[^1].Schedule.Id : null));
    }

    private static Ok<List<TimeZoneChoice>> ListTimeZones(TimeProvider time) =>
        TypedResults.Ok(ScheduleTimeZones.List(time.GetUtcNow()).Select(zone => new TimeZoneChoice(zone.Id, zone.OffsetMinutes)).ToList());

    private static async Task<Ok<List<BotScheduleResponse>>> ListMine(HttpContext context, ScheduleService schedules) =>
        TypedResults.Ok((await schedules.ListMine(context.GetSpaceAccess().UserId, context.RequestAborted))
            .Select(schedule => HideCallSetup(schedule.ToResponse(), context.GetSpaceAccess().Role))
            .ToList());

    private static async Task<Results<Ok<BotScheduleResponse>, NotFound>> TurnOffMine(Guid scheduleId, HttpContext context, ScheduleService schedules)
    {
        var change = await schedules.TurnOffMine(scheduleId, context.GetSpaceAccess().UserId, context.RequestAborted);
        return change.Schedule is null ? TypedResults.NotFound()
            : TypedResults.Ok(HideCallSetup(change.ToResponse(), context.GetSpaceAccess().Role));
    }


    private static BotScheduleResponse HideCallSetup(BotScheduleResponse schedule, MembershipRole role) =>
        role <= MembershipRole.Admin ? schedule : schedule with
        {
            CallPath = null,
            CallAuth = null,
            EventFilter = null,
            CallsDay = null,
            CallsToday = 0,
            CallsRefusedToday = 0,
            CallsStartedToday = 0,
            CallsFilteredToday = 0,
            CallsRepeatedToday = 0,
            LastRefusal = null,
            MaxCallsPerDay = null,
            CallsADayCap = null,
            AcceptingCalls = false,
            EmailSenders = null,
            EmailSenderRule = "listed_senders",
        };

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

    private static async Task<Results<Ok<BotScheduleResponse>, NotFound, ProblemHttpResult>> ReplaceEmailAddress(
        Guid botId,
        Guid scheduleId,
        HttpContext context,
        ScheduleService schedules)
    {
        var change = await schedules.ReplaceEmailAddress(botId, scheduleId, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status409Conflict);
        }

        NoStoreWhenSecret(context, change);
        return change.Schedule is null ? TypedResults.NotFound() : TypedResults.Ok(change.ToResponse());
    }

    private static async Task<Ok<RoutineOptionsResponse>> GetRoutineOptions(
        HttpContext context, PolicyService policies, IOptions<InboundMailOptions> mail)
    {
        var limits = await policies.GetCalls(context.GetSpaceAccess().SpaceId, context.RequestAborted);
        var mailbox = await policies.GetMail(context.GetSpaceAccess().SpaceId, context.RequestAborted);
        return TypedResults.Ok(new RoutineOptionsResponse(
            policies.Deployment.AllowCallRoutines,
            limits.MaxBodyBytes == int.MaxValue ? null : limits.MaxBodyBytes,
            limits.MaxPerRoutinePerHour == int.MaxValue ? null : limits.MaxPerRoutinePerHour,
            limits.MaxPerRoutinePerDay == int.MaxValue ? null : limits.MaxPerRoutinePerDay,
            mail.Value.IsConfigured ? mail.Value.Domain : null,
            mailbox.MaxMessageBytes == int.MaxValue ? null : mailbox.MaxMessageBytes,
            mailbox.MaxAttachments == int.MaxValue ? null : mailbox.MaxAttachments));
    }

    private static async Task<Results<NoContent, NotFound, ProblemHttpResult>> SetSpaceCallLimit(
        SpaceRoutineCallLimitBody body, HttpContext context, ScheduleService schedules)
    {
        if (body.MaxCallsPerDay is <= 0)
        {
            return TypedResults.Problem(title: "Set a positive number of calls a day or use the server's limit.",
                statusCode: StatusCodes.Status400BadRequest);
        }

        var access = context.GetSpaceAccess();
        return await schedules.SetSpaceCallLimit(access.SpaceId, body.MaxCallsPerDay, access.UserId, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.NotFound();
    }


    private static async Task<Results<Ok<BotScheduleResponse>, NotFound>> SetAcceptingCalls(
        Guid botId, Guid scheduleId, ScheduleAcceptingCallsBody body, HttpContext context, ScheduleService schedules)
    {
        var change = await schedules.SetAcceptingCalls(botId, scheduleId, body.AcceptingCalls,
            context.GetSpaceAccess().UserId, context.RequestAborted);
        return change.Schedule is null ? TypedResults.NotFound() : TypedResults.Ok(change.ToResponse());
    }


    private static async Task<Results<Ok<RoutineDeliveryPage>, NotFound, ProblemHttpResult>> ListDeliveries(
        Guid botId, Guid scheduleId, DateTimeOffset? before, Guid? beforeId, HttpContext context, ScheduleService schedules)
    {
        if (before.HasValue != beforeId.HasValue)
        {
            return TypedResults.Problem(title: "The delivery cursor needs both a time and an id.",
                statusCode: StatusCodes.Status400BadRequest);
        }

        var cursor = before is { } at && beforeId is { } id ? new RoutineDeliveryCursor(at.ToUniversalTime(), id) : null;
        var page = await schedules.ListDeliveries(botId, scheduleId, cursor, context.RequestAborted);
        return page is null ? TypedResults.NotFound() : TypedResults.Ok(page);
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
        var accepted = await calls.Receive(routineKey, secret, body, context.RequestAborted, name =>
            context.Request.Headers[name] is { Count: > 0 } values ? values.ToString() : null);
        return accepted ? Results.StatusCode(StatusCodes.Status202Accepted) : Results.StatusCode(StatusCodes.Status404NotFound);
    }

    #endregion

    #region Answers That Hold A Secret

    /// <summary>An answer that holds a call routine's secret or an email routine's address is not kept by anything between here and the person.</summary>
    internal static void NoStoreWhenSecret(HttpContext context, ScheduleChange change)
    {
        if (change.CallSecret is not null || change.EmailAddress is not null)
        {
            context.Response.Headers.CacheControl = "no-store";
        }
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The raw body, read no further than one 16 KiB chunk past <paramref name="maxBytes"/>. Bytes past the limit are discarded.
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
                return new CallBody(ReadOnlyMemory<byte>.Empty, kept.Length + read, TooLarge: true);
            }

            await kept.WriteAsync(buffer.AsMemory(0, read), cancellationToken);
        }

        return new CallBody(kept.GetBuffer().AsMemory(0, (int)kept.Length), kept.Length, TooLarge: false);
    }

    #endregion
}
