namespace Drover.Server.Connectors;

/// <summary>The authenticated connector identity resolved for the current request.</summary>
public sealed record ConnectorAccess(Guid SpaceId, Guid UserId, Guid ConnectorId, Guid CredentialStamp);


public static class ConnectorAccessExtensions
{
    #region Public Methods

    public static ConnectorAccess GetConnectorAccess(this HttpContext context) =>
        context.Features.Get<ConnectorAccess>()
        ?? throw new InvalidOperationException("This endpoint is missing its connector tenant filter.");

    #endregion
}


/// <summary>
/// For authenticated <c>/api/connector/*</c> endpoints, which carry no space in the route: confirms the ticket's user
/// is still a member of the ticket's space, sets <see cref="TenantContext"/>, and opens and commits the tenant
/// transaction.
/// </summary>
public sealed class ConnectorTenantFilter(
    AccountService accounts,
    TenantContext tenant,
    TenantScope scope) : IEndpointFilter
{
    #region Interface Implementations

    public async ValueTask<object?> InvokeAsync(EndpointFilterInvocationContext context, EndpointFilterDelegate next)
    {
        var http = context.HttpContext;
        var cancellationToken = http.RequestAborted;

        if (!http.User.TryReadIdentity(out var identity))
        {
            return TypedResults.Unauthorized();
        }

        var role = await accounts.FindRole(identity.SpaceId, identity.UserId, cancellationToken);

        if (role is null)
        {
            return TypedResults.Unauthorized();
        }

        tenant.SetSpace(identity.SpaceId);
        http.Features.Set(new ConnectorAccess(
            identity.SpaceId,
            identity.UserId,
            identity.ConnectorId,
            identity.CredentialStamp));

        await using var work = await scope.Begin(cancellationToken);
        var result = await next(context);
        var outcome = result is INestedHttpResult nested ? nested.Result : result;

        if (outcome is not IStatusCodeHttpResult { StatusCode: >= 400 })
        {
            await work.Commit(cancellationToken);
        }

        return result;
    }

    #endregion
}
