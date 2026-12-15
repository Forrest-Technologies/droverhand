namespace Drover.Server.Connectors;

/// <summary>
/// Space-scoped routes for a member's own paired computers and connector-scoped routes for pairing, refreshing,
/// reporting state, self-removal, and the job channel (<c>claim</c>, <c>heartbeat</c>, <c>output</c>, <c>result</c>).
/// Connector routes sit outside the antiforgery group and accept <see cref="ConnectorBearer"/> only.
/// </summary>
public static class ConnectorEndpoints
{
    #region Public Methods

    public static IEndpointRouteBuilder MapSpaceConnectorEndpoints(this RouteGroupBuilder root)
    {
        var group = root.MapGroup("/connectors");
        group.MapGet("/screens/{callId:guid}", Screen).WithName("GetScreenPreview");
        group.MapGet("/", List).AddEndpointFilter<TenantScopeFilter>().WithName("ListConnectors");
        group.MapPost("/pairing", CreatePairing).AddEndpointFilter<TenantScopeFilter>().WithName("CreateConnectorPairing");
        group.MapDelete("/{connectorId:guid}", Remove).WithName("RemoveConnector");
        group.MapPut("/{connectorId:guid}/bots", SetBots).AddEndpointFilter<TenantScopeFilter>().WithName("SetConnectorBots");
        return root;
    }

    public static void MapConnectorEndpoints(this IEndpointRouteBuilder app)
    {
        app.MapPost("/api/connector/pair", Pair)
            .RequireRateLimiting(SecurityServiceExtensions.SignInRateLimit)
            .WithBodyLimit(RequestLimits.Account)
            .WithName("PairConnector");

        app.MapPost("/api/connector/refresh", Refresh)
            .RequireRateLimiting(SecurityServiceExtensions.SignInRateLimit)
            .WithBodyLimit(RequestLimits.Account)
            .WithName("RefreshConnector");

        var authenticated = app.MapGroup("/api/connector")
            .RequireAuthorization(new AuthorizeAttribute { AuthenticationSchemes = ConnectorBearer.Scheme });

        CellularEndpoint.Map(authenticated);

        authenticated.MapPut("/state", UpdateState)
            .AddEndpointFilter<ConnectorTenantFilter>()
            .WithName("UpdateConnectorState");

        // Self-removal commits first and then ends any open claims and live jobs in process.
        authenticated.MapDelete("/", RemoveSelf).WithName("RemoveSelfConnector");

        // Job routes manage their own short tenant scopes so long-poll claims never hold a transaction and in-process
        // wakes always fire after commit.
        var jobs = authenticated.MapGroup("/jobs");
        jobs.MapPost("/claim", ClaimJob)
            .WithBodyLimit(RequestLimits.Account)
            .WithName("ClaimConnectorJob");
        jobs.MapPost("/{jobId:guid}/heartbeat", HeartbeatJob)
            .WithBodyLimit(RequestLimits.Account)
            .WithName("HeartbeatConnectorJob");
        jobs.MapPost("/{jobId:guid}/output", OutputJob)
            .WithBodyLimit(ConnectorBroker.MaxOutputBodyBytes)
            .RequireRateLimiting(SecurityServiceExtensions.ConnectorOutputRateLimit)
            .WithName("PostConnectorJobOutput");
        jobs.MapPost("/{jobId:guid}/result", ResultJob)
            .WithBodyLimit(ConnectorBroker.MaxScreenResultBodyBytes)
            .WithName("PostConnectorJobResult");
    }

    #endregion

    #region Space Endpoints

    private static IResult Screen(Guid callId, HttpContext context, ScreenPreviews previews)
    {
        var access = context.GetSpaceAccess();
        context.Response.Headers.CacheControl = "private, no-store";
        context.Response.Headers.XContentTypeOptions = "nosniff";
        return previews.Read(access.SpaceId, access.UserId, callId) is { } bytes
            ? Results.Bytes(bytes, PictureFormat.MediaType(bytes) ?? PictureFormat.Png)
            : Results.NotFound();
    }

    private static async Task<Ok<List<ConnectorSummary>>> List(HttpContext context, ConnectorService connectors) =>
        TypedResults.Ok(await connectors.ListPaired(context.RequestAborted));

    private static async Task<Results<Created<ConnectorPairingResponse>, ProblemHttpResult>> CreatePairing(
        HttpContext context,
        ConnectorService connectors)
    {
        var access = context.GetSpaceAccess();
        var result = await connectors.CreatePairingCode(access.SpaceId, access.UserId, context.RequestAborted);

        if (result.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        var pairing = result.Pairing!;
        return TypedResults.Created($"/api/spaces/{access.SpaceId}/connectors/{pairing.ConnectorId}", pairing);
    }

    private static async Task<Results<NoContent, NotFound>> Remove(
        Guid connectorId,
        HttpContext context,
        ConnectorService connectors)
    {
        var access = context.GetSpaceAccess();
        var removed = await connectors.Remove(access.SpaceId, connectorId, access.UserId, context.RequestAborted);
        return removed ? TypedResults.NoContent() : TypedResults.NotFound();
    }

    private static async Task<Results<Ok<ConnectorSummary>, NotFound, ProblemHttpResult>> SetBots(
        Guid connectorId,
        ConnectorBotsRequest request,
        HttpContext context,
        ConnectorService connectors)
    {
        var access = context.GetSpaceAccess();
        var result = await connectors.SetBots(connectorId, access.UserId, request, context.RequestAborted);

        return result switch
        {
            { Connector: { } connector } => TypedResults.Ok(connector),
            { Problem: { } problem } => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.NotFound(),
        };
    }

    #endregion

    #region Connector Endpoints

    private static async Task<IResult> Pair(
        PairConnectorRequest request,
        HttpContext context,
        ConnectorService connectors)
    {
        var result = await connectors.Pair(request, context.RequestAborted);

        return result.Outcome switch
        {
            PairConnectorOutcome.Paired => PairSuccess(result.Connector!),
            PairConnectorOutcome.Invalid or PairConnectorOutcome.Refused =>
                TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.Unauthorized(),
        };
    }

    private static async Task<IResult> Refresh(
        ConnectorRefreshRequest request,
        HttpContext context,
        IOptionsMonitor<BearerTokenOptions> options,
        TimeProvider time)
    {
        if (string.IsNullOrEmpty(request.RefreshToken))
        {
            return TypedResults.Unauthorized();
        }

        var ticket = options.Get(ConnectorBearer.Scheme).RefreshTokenProtector.Unprotect(request.RefreshToken);

        if (ticket?.Properties.ExpiresUtc is not { } expires
            || expires <= time.GetUtcNow()
            || !await ConnectorBearer.IsCurrent(ticket.Principal, context))
        {
            return TypedResults.Unauthorized();
        }

        return TypedResults.SignIn(ticket.Principal, authenticationScheme: ConnectorBearer.Scheme);
    }

    private static async Task<Results<NoContent, UnauthorizedHttpResult, ProblemHttpResult>> UpdateState(
        ConnectorStateRequest request,
        HttpContext context,
        ConnectorService connectors)
    {
        var access = context.GetConnectorAccess();
        var result = await connectors.UpdateState(
            access.ConnectorId,
            access.CredentialStamp,
            request,
            context.RequestAborted);

        return result.Outcome switch
        {
            UpdateConnectorStateOutcome.Updated => TypedResults.NoContent(),
            UpdateConnectorStateOutcome.Invalid =>
                TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.Unauthorized(),
        };
    }

    private static async Task<Results<NoContent, UnauthorizedHttpResult>> RemoveSelf(
        HttpContext context,
        ConnectorService connectors)
    {
        if (!context.User.TryReadIdentity(out var identity))
        {
            return TypedResults.Unauthorized();
        }

        var removed = await connectors.RemoveSelf(
            identity.SpaceId,
            identity.ConnectorId,
            identity.CredentialStamp,
            identity.UserId,
            context.RequestAborted);
        return removed ? TypedResults.NoContent() : TypedResults.Unauthorized();
    }

    #endregion

    #region Job Endpoints

    private static async Task<Results<Ok<ConnectorJobAssignment>, NoContent, UnauthorizedHttpResult>> ClaimJob(
        HttpContext context,
        ConnectorBroker broker,
        IHostApplicationLifetime lifetime)
    {
        if (!context.User.TryReadIdentity(out var identity))
        {
            return TypedResults.Unauthorized();
        }

        using var stopping = CancellationTokenSource.CreateLinkedTokenSource(
            context.RequestAborted,
            lifetime.ApplicationStopping);

        var result = await broker.Claim(
            identity.SpaceId,
            identity.UserId,
            identity.ConnectorId,
            identity.CredentialStamp,
            stopping.Token);

        return result.Outcome switch
        {
            ClaimJobOutcome.Assigned => TypedResults.Ok(result.Job!),
            ClaimJobOutcome.Unauthorized => TypedResults.Unauthorized(),
            _ => TypedResults.NoContent(),
        };
    }

    private static async Task<Results<Ok<ConnectorJobHeartbeatResponse>, Conflict, UnauthorizedHttpResult>> HeartbeatJob(
        Guid jobId,
        ConnectorJobHeartbeatRequest request,
        HttpContext context,
        ConnectorBroker broker)
    {
        if (!context.User.TryReadIdentity(out var identity))
        {
            return TypedResults.Unauthorized();
        }

        var outcome = await broker.Heartbeat(
            identity.SpaceId,
            identity.UserId,
            identity.ConnectorId,
            jobId,
            request.ClaimId,
            context.RequestAborted);

        return outcome switch
        {
            HeartbeatJobOutcome.Renewed => TypedResults.Ok(new ConnectorJobHeartbeatResponse(Cancel: false)),
            HeartbeatJobOutcome.Cancel => TypedResults.Ok(new ConnectorJobHeartbeatResponse(Cancel: true)),
            _ => TypedResults.Conflict(),
        };
    }

    private static async Task<IResult> OutputJob(
        Guid jobId,
        ConnectorJobOutputRequest request,
        HttpContext context,
        ConnectorBroker broker)
    {
        if (!context.User.TryReadIdentity(out var identity))
        {
            return TypedResults.Unauthorized();
        }

        var result = await broker.SubmitOutput(
            identity.SpaceId,
            identity.UserId,
            identity.ConnectorId,
            jobId,
            request,
            context.RequestAborted);

        return ToWriteResult(result);
    }

    private static async Task<IResult> ResultJob(
        Guid jobId,
        ConnectorJobResultRequest request,
        HttpContext context,
        ConnectorBroker broker)
    {
        if (!context.User.TryReadIdentity(out var identity))
        {
            return TypedResults.Unauthorized();
        }

        var result = await broker.SubmitResult(
            identity.SpaceId,
            identity.UserId,
            identity.ConnectorId,
            jobId,
            request,
            context.RequestAborted);

        return ToWriteResult(result);
    }

    #endregion

    #region Private Methods

    private static ConnectorPairSignInResult PairSuccess(PairedConnector paired)
    {
        var principal = ConnectorBearer.BuildPrincipal(
            paired.UserId,
            paired.SpaceId,
            paired.ConnectorId,
            paired.CredentialStamp);
        return new ConnectorPairSignInResult(principal, paired);
    }

    private static IResult ToWriteResult(JobWriteResult result) => result.Outcome switch
    {
        JobWriteOutcome.Accepted => TypedResults.NoContent(),
        JobWriteOutcome.Invalid =>
            TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status400BadRequest),
        JobWriteOutcome.TooLarge =>
            TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status413PayloadTooLarge),
        JobWriteOutcome.Gone => TypedResults.StatusCode(StatusCodes.Status410Gone),
        _ => TypedResults.Conflict(),
    };

    #endregion
}
