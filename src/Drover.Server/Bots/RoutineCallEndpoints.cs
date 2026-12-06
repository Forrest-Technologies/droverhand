namespace Drover.Server.Bots;

/// <summary>
/// The address another system calls to start a call routine: <c>POST /api/calls/{routineKey}</c>, with the routine's
/// secret in the <c>X-Drover-Secret</c> header. No one is signed in, so it sits outside the antiforgery filter, the
/// space membership check, and every tenant scope; <see cref="RoutineCalls"/> finds the routine and does the rest.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item>A call that started the routine is answered <c>202</c> with an empty body as soon as its run is queued. The
/// bot's reply is never returned.</item>
/// <item>Every refusal is <c>404</c> with an empty body, whatever its reason, so the address tells a stranger nothing.</item>
/// <item>The body is read here, before any tenant scope is opened, and no further than one byte past the deployment's
/// <c>MaxCallBodyBytes</c>. The server's own body limit does not apply, because its refusal would answer differently.</item>
/// </list>
/// </remarks>
public static class RoutineCallEndpoints
{
    #region Private Fields

    private const int ReadChunkBytes = 16 * 1024;

    #endregion

    #region Public Methods

    public static IEndpointRouteBuilder MapRoutineCalls(this IEndpointRouteBuilder app)
    {
        app.MapPost($"{RoutineCallPaths.Prefix}{{routineKey}}", Call)
            .AllowAnonymous()
            .WithBodyLimit(long.MaxValue)
            .ExcludeFromDescription();
        return app;
    }

    #endregion

    #region Endpoints

    private static async Task<IResult> Call(
        string routineKey,
        HttpContext context,
        RoutineCalls calls,
        IOptions<DeploymentPolicyOptions> deployment)
    {
        var secret = context.Request.Headers[RoutineCallPaths.SecretHeader] is { Count: 1 } header ? header[0] : null;
        var body = await ReadBody(context.Request, deployment.Value.Rules.MaxCallBodyBytes, context.RequestAborted);
        var started = await calls.Receive(routineKey, secret, body, context.RequestAborted);
        context.Response.Headers.CacheControl = "no-store";
        return started ? Results.StatusCode(StatusCodes.Status202Accepted) : Results.StatusCode(StatusCodes.Status404NotFound);
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The body as text, read no further than one byte past <paramref name="maxBytes"/>. A longer body is marked too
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
