namespace Drover.Server.Connectors;

/// <summary>
/// Space-scoped routes for a member's own paired computers and connector-scoped routes for pairing, refreshing,
/// reporting state, and self-removal. Connector routes sit outside the antiforgery group and accept
/// <see cref="ConnectorBearer"/> only.
/// </summary>
public static class ConnectorEndpoints
{
    #region Public Methods

    public static IEndpointRouteBuilder MapSpaceConnectorEndpoints(this RouteGroupBuilder space)
    {
        var group = space.MapGroup("/connectors");
        group.MapGet("/", List).WithName("ListConnectors");
        group.MapPost("/pairing", CreatePairing).WithName("CreateConnectorPairing");
        group.MapDelete("/{connectorId:guid}", Remove).WithName("RemoveConnector");
        return space;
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
            .RequireAuthorization(new AuthorizeAttribute { AuthenticationSchemes = ConnectorBearer.Scheme })
            .AddEndpointFilter<ConnectorTenantFilter>();

        authenticated.MapPut("/state", UpdateState).WithName("UpdateConnectorState");
        authenticated.MapDelete("/", RemoveSelf).WithName("RemoveSelfConnector");
    }

    #endregion

    #region Space Endpoints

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
        var removed = await connectors.Remove(connectorId, access.UserId, context.RequestAborted);
        return removed ? TypedResults.NoContent() : TypedResults.NotFound();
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
        var access = context.GetConnectorAccess();
        var removed = await connectors.RemoveSelf(
            access.ConnectorId,
            access.CredentialStamp,
            access.UserId,
            context.RequestAborted);
        return removed ? TypedResults.NoContent() : TypedResults.Unauthorized();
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

    #endregion
}
