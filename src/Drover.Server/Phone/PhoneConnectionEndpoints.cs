namespace Drover.Server.Phone;

/// <summary>
/// The space's phone connections, unique per space and provider kind. Reading them, connecting one, replacing its key
/// and disconnecting it run under the tenant scope filter. Testing waits on the provider, so it sits outside the filter
/// and the service opens its own short scopes around the call. Any member may read; only an owner or admin may change
/// or test. No response carries the key: each connection says <c>HasKey</c> and nothing more.
/// </summary>
public static class PhoneConnectionEndpoints
{
    #region Public Methods

    public static IEndpointRouteBuilder MapPhoneConnectionEndpoints(this RouteGroupBuilder space)
    {
        var scoped = space.MapGroup("/phone-connections").AddEndpointFilter<TenantScopeFilter>();
        scoped.MapGet("/", Read).WithName("GetPhoneConnections");
        scoped.MapPost("/", Connect).RequireSpaceRole(MembershipRole.Admin).WithName("ConnectPhoneConnection");
        scoped.MapPost("/{kind}/key", ReplaceKey).RequireSpaceRole(MembershipRole.Admin).WithName("ReplacePhoneConnectionKey");
        scoped.MapDelete("/{kind}", Disconnect).RequireSpaceRole(MembershipRole.Admin).WithName("DisconnectPhoneConnection");

        var calling = space.MapGroup("/phone-connections");
        calling.MapPost("/{kind}/test", Test).RequireSpaceRole(MembershipRole.Admin).WithName("TestPhoneConnection");
        return space;
    }

    #endregion

    #region Endpoints

    private static async Task<Ok<PhoneConnectionViewResponse>> Read(HttpContext context, PhoneConnectionService phones)
    {
        var view = await phones.Read(context.RequestAborted);
        return TypedResults.Ok(new PhoneConnectionViewResponse(
            [.. view.Connections.Select(connection => ToResponse(connection, view.Kinds))],
            [.. view.Kinds.Select(ToKind)],
            view.PhoneCallsAllowed));
    }

    private static async Task<Results<Ok<PhoneConnectionResponse>, ProblemHttpResult>> Connect(
        SetPhoneConnectionRequest request,
        HttpContext context,
        PhoneConnectionService phones)
    {
        var change = await phones.Connect(request, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            var statusCode = change.IsConflict ? StatusCodes.Status409Conflict : StatusCodes.Status400BadRequest;
            return TypedResults.Problem(title: problem, statusCode: statusCode);
        }

        return TypedResults.Ok(ToResponse(change.Connection!, phones.OfferedKinds()));
    }

    private static async Task<Results<Ok<PhoneConnectionResponse>, NotFound, ProblemHttpResult>> ReplaceKey(
        string kind,
        ReplacePhoneKeyRequest request,
        HttpContext context,
        PhoneConnectionService phones)
    {
        var change = await phones.ReplaceKey(kind, request.ApiKey, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.Connection is { } connection ? TypedResults.Ok(ToResponse(connection, phones.OfferedKinds())) : TypedResults.NotFound();
    }

    private static async Task<Results<NoContent, NotFound, ProblemHttpResult>> Disconnect(
        string kind,
        HttpContext context,
        PhoneConnectionService phones)
    {
        var change = await phones.Disconnect(kind, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.Connection is not null ? TypedResults.NoContent() : TypedResults.NotFound();
    }

    private static async Task<Results<Ok<PhoneConnectionTestResponse>, NotFound, ProblemHttpResult>> Test(
        string kind,
        HttpContext context,
        PhoneConnectionService phones)
    {
        var test = await phones.Test(kind, context.RequestAborted);

        if (test is null)
        {
            return TypedResults.NotFound();
        }

        if (test.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        var result = test.Result!;
        return TypedResults.Ok(new PhoneConnectionTestResponse(
            result.Succeeded,
            result.Failure?.ToWireName(),
            result.Message,
            ToResponse(test.Connection!, phones.OfferedKinds())));
    }

    #endregion

    #region Private Methods

    private static PhoneConnectionResponse ToResponse(PhoneConnection connection, IReadOnlyList<IPhoneCallerProvider> kinds)
    {
        var provider = kinds.FirstOrDefault(kind => kind.Kind == connection.Kind);
        var capabilities = provider?.Capabilities ?? PhoneCapabilities.None;
        IReadOnlyList<string> tools = connection.Status is ConnectionStatus.Ready ? capabilities.ToToolLabels() : [];

        return new(
            connection.Kind,
            provider?.DisplayName ?? connection.Kind,
            connection.KeySecretId is not null,
            connection.Status.ToString().ToLowerInvariant(),
            connection.TestedAt,
            connection.LastError,
            capabilities.ToWireNames(),
            tools);
    }

    private static PhoneConnectionKindResponse ToKind(IPhoneCallerProvider kind) =>
        new(
            kind.Kind,
            kind.DisplayName,
            kind.KeyHint ?? string.Empty,
            kind.Capabilities.ToWireNames(),
            kind.Capabilities.ToToolLabels());

    #endregion
}
