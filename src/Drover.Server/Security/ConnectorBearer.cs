namespace Drover.Server.Security;

/// <summary>The connector identity carried inside a <see cref="ConnectorBearer"/> ticket.</summary>
public sealed record ConnectorIdentity(Guid SpaceId, Guid UserId, Guid ConnectorId, Guid CredentialStamp);


/// <summary>
/// Dedicated opaque bearer scheme for a person's paired local connector. Isolated from <see cref="NativeBearer"/> and
/// the session cookie: each scheme uses its own Data Protection purpose, so a token or refresh token from one never
/// unprotects under the other. Every request and every refresh verifies in its own DI scope that the person is still a
/// member of the space and the connector row still exists with the ticket's <c>credential_stamp</c>.
/// </summary>
public static class ConnectorBearer
{
    #region Constants

    public const string Scheme = "ConnectorBearer";

    private const string Prefix = "Bearer ";

    private const string SpaceClaim = "drover:connector_space";

    private const string ConnectorClaim = "drover:connector";

    private const string StampClaim = "drover:connector_stamp";

    #endregion

    #region Properties

    public static TimeSpan AccessTokenLifetime { get; } = TimeSpan.FromMinutes(10);

    public static TimeSpan RefreshTokenLifetime { get; } = TimeSpan.FromDays(30);

    #endregion

    #region Public Methods

    public static AuthenticationBuilder AddConnectorBearer(this AuthenticationBuilder authentication) =>
        authentication.AddBearerToken(Scheme, options =>
        {
            options.BearerTokenExpiration = AccessTokenLifetime;
            options.RefreshTokenExpiration = RefreshTokenLifetime;
            options.Events.OnMessageReceived = ValidateAccess;
        });

    public static ClaimsPrincipal BuildPrincipal(
        Guid userId,
        Guid spaceId,
        Guid connectorId,
        Guid credentialStamp)
    {
        var identity = new ClaimsIdentity(
            [
                new Claim(ClaimTypes.NameIdentifier, userId.ToString()),
                new Claim(SpaceClaim, spaceId.ToString()),
                new Claim(ConnectorClaim, connectorId.ToString()),
                new Claim(StampClaim, credentialStamp.ToString()),
            ],
            Scheme);
        return new ClaimsPrincipal(identity);
    }

    public static bool TryReadIdentity(this ClaimsPrincipal principal, out ConnectorIdentity identity)
    {
        identity = null!;

        if (!Guid.TryParse(principal.FindFirstValue(ClaimTypes.NameIdentifier), out var userId)
            || userId == Guid.Empty
            || !Guid.TryParse(principal.FindFirstValue(SpaceClaim), out var spaceId)
            || spaceId == Guid.Empty
            || !Guid.TryParse(principal.FindFirstValue(ConnectorClaim), out var connectorId)
            || connectorId == Guid.Empty
            || !Guid.TryParse(principal.FindFirstValue(StampClaim), out var credentialStamp)
            || credentialStamp == Guid.Empty)
        {
            return false;
        }

        identity = new ConnectorIdentity(spaceId, userId, connectorId, credentialStamp);
        return true;
    }

    public static async Task<bool> IsCurrent(ClaimsPrincipal principal, HttpContext context)
    {
        if (!principal.TryReadIdentity(out var identity))
        {
            return false;
        }

        var cancellationToken = context.RequestAborted;

        // Own scope, so a bearer check never touches the request's tenant context.
        await using var scope = context.RequestServices.GetRequiredService<IServiceScopeFactory>().CreateAsyncScope();
        var services = scope.ServiceProvider;
        var role = await services.GetRequiredService<AccountService>()
            .FindRole(identity.SpaceId, identity.UserId, cancellationToken);

        return role is not null
            && await services.GetRequiredService<ConnectorService>().IsCredentialCurrent(
                identity.SpaceId,
                identity.UserId,
                identity.ConnectorId,
                identity.CredentialStamp,
                cancellationToken);
    }

    #endregion

    #region Private Methods

    private static async Task ValidateAccess(MessageReceivedContext context)
    {
        if (!NativeBearer.HasBearerHeader(context.HttpContext))
        {
            context.NoResult();
            return;
        }

        var token = context.Request.Headers.Authorization.ToString()[Prefix.Length..];
        var ticket = context.Options.BearerTokenProtector.Unprotect(token);
        var now = context.HttpContext.RequestServices.GetRequiredService<TimeProvider>().GetUtcNow();

        if (ticket?.Properties.ExpiresUtc is not { } expires
            || expires <= now
            || !await IsCurrent(ticket.Principal, context.HttpContext))
        {
            context.Fail("The connector credential has expired or ended.");
            return;
        }

        context.Principal = ticket.Principal;
        context.Properties = ticket.Properties;
        context.Success();
    }

    #endregion
}
