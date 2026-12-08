namespace Drover.Server.Connectors;

/// <summary>
/// Issues the <see cref="ConnectorBearer"/> token response through <see cref="TypedResults.SignIn"/> and adds the
/// paired connector's display fields (<c>connectorId</c>, <c>connectorName</c>, <c>accountName</c>, <c>spaceName</c>)
/// to the JSON payload without putting any token on a contract type.
/// </summary>
internal sealed class ConnectorPairSignInResult(ClaimsPrincipal principal, PairedConnector paired) : IResult
{
    #region Interface Implementations

    public async Task ExecuteAsync(HttpContext httpContext)
    {
        var originalBody = httpContext.Response.Body;
        using var buffer = new MemoryStream();
        httpContext.Response.Body = buffer;

        try
        {
            await TypedResults.SignIn(principal, authenticationScheme: ConnectorBearer.Scheme)
                .ExecuteAsync(httpContext);
        }
        finally
        {
            httpContext.Response.Body = originalBody;
        }

        buffer.Position = 0;
        var payload = (await JsonNode.ParseAsync(buffer, cancellationToken: httpContext.RequestAborted))!.AsObject();
        payload["connectorId"] = paired.ConnectorId;
        payload["connectorName"] = paired.ConnectorName;
        payload["accountName"] = paired.AccountName;
        payload["spaceName"] = paired.SpaceName;

        httpContext.Response.ContentLength = null;
        httpContext.Response.Headers.CacheControl = "no-store";
        await httpContext.Response.WriteAsJsonAsync(payload, httpContext.RequestAborted);
    }

    #endregion
}
