namespace Drover.Server.Voice;

/// <summary>
/// A live call with a conversation's bot, as one WebSocket. It is authorized like sending a message there: the
/// same sign-in, the same membership check, and a conversation the caller can read. A WebSocket handshake is a GET,
/// which carries no antiforgery token, so a browser's request must come from this server's own origin; a native
/// client sends no <c>Origin</c> and is let through on its bearer session. Everything that can refuse the call does
/// so before the upgrade, as a problem with a sentence. No tenant transaction is ever open while the socket is.
/// </summary>
public static class VoiceCallEndpoint
{
    #region Public Methods

    public static IEndpointRouteBuilder MapVoiceCallEndpoint(this RouteGroupBuilder space)
    {
        space.MapGet("/threads/{threadId:guid}/call/capabilities", GetCallCapabilities)
            .WithName("GetCallCapabilities")
            .WithSummary("Whether a live call in this conversation can show a face. The answer is one boolean and names no provider, face, or key.");
        space.MapGet("/threads/{threadId:guid}/call", Call)
            .WithName("CallBot")
            .WithSummary("A live spoken conversation with the thread's bot, as a WebSocket. Binary frames are audio; text frames are JSON.");
        return space;
    }

    /// <summary>
    /// Whether a request may open a socket here as far as its <c>Origin</c> says: none at all (not a browser), this
    /// server's own, or the public address the operator configured.
    /// </summary>
    public static bool IsOwnOrigin(HttpRequest request, Uri? publicAddress)
    {
        var origin = request.Headers.Origin.ToString();

        if (origin.Length == 0)
        {
            return true;
        }

        return Uri.TryCreate(origin, UriKind.Absolute, out var from)
            && (SameOrigin(from, new UriBuilder(request.Scheme, request.Host.Host, request.Host.Port ?? -1).Uri)
                || (publicAddress is not null && SameOrigin(from, publicAddress)));
    }

    internal static AvatarVideoLimits SelectAvatarVideoLimits(string? requested) =>
        requested is "narrow" ? AvatarVideoLimits.Narrow : AvatarVideoLimits.Default;

    #endregion

    #region Endpoints

    private static async Task<Results<Ok<CallCapabilitiesResponse>, NotFound>> GetCallCapabilities(
        Guid threadId,
        HttpContext context,
        VoiceService voice)
    {
        var access = context.GetSpaceAccess();
        return await voice.GetCallCapabilities(access.SpaceId, access.UserId, threadId, context.RequestAborted) is { } capabilities
            ? TypedResults.Ok(capabilities)
            : TypedResults.NotFound();
    }

    private static async Task Call(
        Guid threadId,
        HttpContext context,
        VoiceService voice,
        CallAvatars avatars,
        IConfiguration configuration,
        IHostApplicationLifetime lifetime,
        TimeProvider time,
        ILoggerFactory loggers)
    {
        if (!IsOwnOrigin(context.Request, PublicAddress.Read(configuration)))
        {
            await TypedResults.Problem(title: "A live call can only be opened from DroverHand itself.", statusCode: StatusCodes.Status403Forbidden)
                .ExecuteAsync(context);
            return;
        }

        var access = context.GetSpaceAccess();
        var videoAtStart = context.Request.Query["avatar"] == "1";
        var prepared = await voice.PrepareCall(
            access.SpaceId,
            access.UserId,
            threadId,
            videoAtStart,
            context.RequestAborted);

        if (prepared.Value is not { } plan)
        {
            await prepared.Problem!.ToProblem().ExecuteAsync(context);
            return;
        }

        if (!context.WebSockets.IsWebSocketRequest)
        {
            // A plain request that got this far would have been let in: a client asks this way first, to read a
            // refusal's sentence, which a WebSocket handshake cannot carry back to it.
            await TypedResults.Problem(title: "Open a live call as a WebSocket.", statusCode: StatusCodes.Status426UpgradeRequired).ExecuteAsync(context);
            return;
        }

        // The face starts connecting while the model does, so the call waits for the slower of the two and not for
        // one after the other. A face the call never comes to show is let go.
        var avatarLog = loggers.CreateLogger<CallAvatars>();
        var videoLimits = SelectAvatarVideoLimits(context.Request.Query["video"].ToString());
        var early = videoAtStart ? avatars.ForCall(plan, avatarLog, videoLimits) : null;
        early?.Connect(context.RequestAborted);

        try
        {
            // The provider is reached before the upgrade, so a call it refuses is still answered with a problem.
            var opened = await voice.OpenCall(plan, context.RequestAborted);

            if (opened.Value is not { } session)
            {
                await opened.Problem!.ToProblem().ExecuteAsync(context);
                return;
            }

            await using (session)
            {
                using var socket = await context.WebSockets.AcceptWebSocketAsync();
                await using var guard = SessionGuard.Start(context);
                using var ending = CancellationTokenSource.CreateLinkedTokenSource(context.RequestAborted, lifetime.ApplicationStopping, guard.Ended);
                var binaryVideo = context.Request.Query[VoiceCallBinary.QueryKey] == VoiceCallBinary.BinaryFormat;
                var avatarAcks = context.Request.Query[VoiceCallMessages.AvatarAcksQuery] == VoiceCallMessages.AvatarAcksOn;
                var call = new VoiceCallSession(
                    plan,
                    session,
                    socket,
                    voice,
                    time,
                    loggers.CreateLogger(typeof(VoiceCallEndpoint)),
                    binaryVideo,
                    avatarAcks);
                call.UseAvatar(
                    () => Interlocked.Exchange(ref early, null) ?? avatars.ForCall(plan, avatarLog, videoLimits),
                    startOn: videoAtStart);

                await call.Run(lifetime.ApplicationStopping, ending.Token);
            }
        }
        finally
        {
            if (Interlocked.Exchange(ref early, null) is { } unused)
            {
                await unused.Abandon();
            }
        }
    }

    #endregion

    #region Private Methods

    private static bool SameOrigin(Uri one, Uri other) =>
        string.Equals(one.Scheme, other.Scheme, StringComparison.OrdinalIgnoreCase)
        && string.Equals(one.IdnHost, other.IdnHost, StringComparison.OrdinalIgnoreCase)
        && one.Port == other.Port;

    #endregion
}
