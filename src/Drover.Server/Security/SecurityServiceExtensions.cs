namespace Drover.Server.Security;

/// <summary>How many sign-in or setup attempts one address may make in a window.</summary>
public sealed class SignInRateLimitOptions
{
    public int PermitLimit { get; set; } = 10;

    public TimeSpan Window { get; set; } = TimeSpan.FromMinutes(1);
}

/// <summary>
/// How many calls to routine addresses one address may make in a window, across every routine on the server. A CI
/// system on one outgoing address shares it, and so does every caller behind a proxy that is not named in
/// <c>Drover:Proxy:TrustedAddresses</c>.
/// </summary>
public sealed class RoutineCallRateLimitOptions
{
    public int PermitLimit { get; set; } = 60;

    public TimeSpan Window { get; set; } = TimeSpan.FromMinutes(1);
}


/// <summary>How many output chunks one paired connector may post in a window.</summary>
public sealed class ConnectorOutputRateLimitOptions
{
    public int PermitLimit { get; set; } = 120;

    public TimeSpan Window { get; set; } = TimeSpan.FromMinutes(1);
}

public static class SecurityServiceExtensions
{
    #region Constants

    public const string SignInRateLimit = "sign-in";

    public const string PushTestRateLimit = "push-test";

    /// <summary>
    /// The limit on calls to routine addresses from one address, with numbers of its own in
    /// <see cref="RoutineCallRateLimitOptions"/>. A call past it is answered as every other refused call is: an empty 404.
    /// </summary>
    public const string RoutineCallRateLimit = "routine-call";

    public const string ConnectorOutputRateLimit = "connector-output";

    public const string AntiforgeryHeader = "X-XSRF-TOKEN";

    public const string AntiforgeryCookie = "XSRF-TOKEN";

    #endregion

    #region Public Methods

    /// <summary>
    /// Cookie sign-in, antiforgery for state-changing requests, and the rate limit on sign-in. The cookies are
    /// <c>HttpOnly</c>, always <c>Secure</c> whatever scheme the request came in on, and carry the <c>__Host-</c>
    /// prefix, so a browser only keeps them for a secure origin: HTTPS, or <c>http://localhost</c>.
    /// </summary>
    public static IServiceCollection AddDroverSecurity(this IServiceCollection services, IConfiguration configuration)
    {
        var previewOrigin = PreviewOrigin.Read(configuration);
        services.Configure<SignInRateLimitOptions>(configuration.GetSection("Drover:SignInRateLimit"));
        services.Configure<RoutineCallRateLimitOptions>(configuration.GetSection("Drover:RoutineCallRateLimit"));
        services.Configure<ConnectorOutputRateLimitOptions>(configuration.GetSection("Drover:ConnectorOutputRateLimit"));
        services.Configure<ConversationExportLimitOptions>(configuration.GetSection("Drover:ConversationExportLimit"));
        services.TryAddSingleton<ConversationExportLimiter>();
        services.AddAuthentication(NativeBearer.SelectForApi)
            .AddCookie(ConfigureSessionCookie)
            .AddNativeBearer()
            .AddConnectorBearer();
        services.AddAuthorization();
        services.TryAddSingleton(TimeProvider.System);
        services.AddAntiforgery(ConfigureAntiforgery);
        services.Configure<CookiePolicyOptions>(options => options.Secure = CookieSecurePolicy.Always);
        services.AddTrustedProxies(configuration);
        services.AddSingleton<PreviewGrantStore>();
        services.AddSingleton<PreviewFileService>();
        services.AddSingleton<ConversationSearchLimiter>();
        if (previewOrigin is not null)
        {
            services.AddSingleton(previewOrigin);
        }
        services.AddRateLimiter(options =>
        {
            options.RejectionStatusCode = StatusCodes.Status429TooManyRequests;
            options.AddPolicy(SignInRateLimit, PartitionByAddress);
            options.AddPolicy(PushTestRateLimit, PartitionByPerson);
            options.AddPolicy(RoutineCallRateLimit, new RoutineCallRateLimitPolicy());
            options.AddPolicy(ConnectorOutputRateLimit, PartitionByConnector);
        });
        return services;
    }

    #endregion

    #region Private Methods

    private static void ConfigureSessionCookie(CookieAuthenticationOptions options)
    {
        options.Cookie.Name = "__Host-Drover.Session";
        options.Cookie.HttpOnly = true;
        options.Cookie.SecurePolicy = CookieSecurePolicy.Always;
        options.Cookie.SameSite = SameSiteMode.Lax;
        options.Cookie.Path = "/";
        options.SlidingExpiration = true;
        options.ExpireTimeSpan = SessionService.IdleLimit;

        // An API answers with a status code, never a redirect to a sign-in page.
        options.Events.OnValidatePrincipal = SessionStamp.Validate;
        options.Events.OnRedirectToLogin = context => Refuse(context.Response, StatusCodes.Status401Unauthorized);
        options.Events.OnRedirectToAccessDenied = context => Refuse(context.Response, StatusCodes.Status403Forbidden);
    }

    private static void ConfigureAntiforgery(AntiforgeryOptions options)
    {
        options.HeaderName = AntiforgeryHeader;
        options.Cookie.Name = "__Host-Drover.Antiforgery";
        options.Cookie.HttpOnly = true;

        // Not "Always": antiforgery refuses to answer a plain-HTTP request under that setting, which breaks
        // http://localhost. The cookie is still always Secure: over HTTPS this sets it, and over plain HTTP the
        // cookie policy stamps Secure on every cookie the server sends.
        options.Cookie.SecurePolicy = CookieSecurePolicy.SameAsRequest;
        options.Cookie.SameSite = SameSiteMode.Strict;
        options.Cookie.Path = "/";
    }

    private static RateLimitPartition<string> PartitionByAddress(HttpContext context)
    {
        var limits = context.RequestServices.GetRequiredService<IOptions<SignInRateLimitOptions>>().Value;
        return Partition(context, limits.PermitLimit, limits.Window);
    }

    // Runs after sign-in, so the person is known: the limit is theirs, whatever address they come from and however many
    // people share an address behind a proxy. How many tests a minute is a rule of the deployment.
    private static RateLimitPartition<string> PartitionByPerson(HttpContext context)
    {
        var permits = context.RequestServices.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules.MaxPushTestsPerMinute;
        var person = context.User.Identity?.IsAuthenticated == true ? context.User.GetUserId().ToString() : null;
        return person is null
            ? Partition(context, permits, TimeSpan.FromMinutes(1))
            : RateLimitPartition.GetFixedWindowLimiter(
                $"person:{person}",
                _ => new FixedWindowRateLimiterOptions { PermitLimit = permits, Window = TimeSpan.FromMinutes(1), QueueLimit = 0 });
    }

    private static RateLimitPartition<string> PartitionByConnector(HttpContext context)
    {
        var limits = context.RequestServices.GetRequiredService<IOptions<ConnectorOutputRateLimitOptions>>().Value;
        return context.User.TryReadIdentity(out var identity)
            ? RateLimitPartition.GetFixedWindowLimiter(
                $"connector:{identity.ConnectorId}",
                _ => new FixedWindowRateLimiterOptions { PermitLimit = limits.PermitLimit, Window = limits.Window, QueueLimit = 0 })
            : Partition(context, limits.PermitLimit, limits.Window);
    }

    private static RateLimitPartition<string> Partition(HttpContext context, int permits, TimeSpan window) =>
        RateLimitPartition.GetFixedWindowLimiter(
            context.Connection.RemoteIpAddress?.ToString() ?? "unknown",
            _ => new FixedWindowRateLimiterOptions { PermitLimit = permits, Window = window, QueueLimit = 0 });

    private static Task Refuse(HttpResponse response, int statusCode)
    {
        response.StatusCode = statusCode;
        return Task.CompletedTask;
    }

    #endregion

    #region Nested Types

    /// <summary>
    /// The per-address limit on routine calls. Its refusal has the same status, body and headers as every other
    /// refused call.
    /// </summary>
    private sealed class RoutineCallRateLimitPolicy : IRateLimiterPolicy<string>
    {
        #region Interface Implementations

        public Func<OnRejectedContext, CancellationToken, ValueTask>? OnRejected { get; } = (context, _) =>
        {
            context.HttpContext.Response.StatusCode = StatusCodes.Status404NotFound;
            context.HttpContext.Response.Headers.CacheControl = "no-store";
            return ValueTask.CompletedTask;
        };

        public RateLimitPartition<string> GetPartition(HttpContext httpContext)
        {
            var limits = httpContext.RequestServices.GetRequiredService<IOptions<RoutineCallRateLimitOptions>>().Value;
            return Partition(httpContext, limits.PermitLimit, limits.Window);
        }

        #endregion
    }

    #endregion
}
