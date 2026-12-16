namespace Drover.Server.Voice;

internal sealed record CellularPoll(
    string Build,
    Guid Session,
    bool Wait = false,
    bool? AnnounceAsAi = null,
    bool? AskBeforeContinuing = null);

/// <summary>The server supplies each bot or diagnostic offer. The phone can only echo its own pending offer.</summary>
internal sealed class CellularEndpoint(
    IConfiguration configuration,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time,
    ILogger<CellularEndpoint> logger,
    CellularCalls? calls = null)
{
    #region Private Fields

    private readonly ConcurrentDictionary<Guid, byte> busy = new();

    #endregion

    #region Public Methods

    public static void Map(RouteGroupBuilder authenticated)
    {
        // The parent route authenticates the paired connector. Apply transport restrictions to every
        // cellular route before model binding, long polling or WebSocket acceptance.
        var cellular = authenticated.MapGroup("/cellular/v1")
            .RequireAuthorization(policy => policy
                .RequireAuthenticatedUser()
                .RequireAssertion(access => access.Resource is HttpContext http
                    && http.Request.IsHttps && !http.Request.Headers.ContainsKey("Origin")));

        cellular.MapGet("/offer", (HttpContext context, CellularEndpoint endpoint) =>
        {
            context.Response.Headers.CacheControl = "no-store";
            return endpoint.ForRequest(context) is { } offer ? Results.Ok(offer) : Results.NotFound();
        }).WithName("GetCellularOffer");

        cellular.MapPost("/poll", async (HttpContext context, CellularPoll body, CellularCalls queue) =>
        {
            context.Response.Headers.CacheControl = "no-store";
            if (!context.User.TryReadIdentity(out var identity))
            {
                return Results.Unauthorized();
            }

            var offer = await queue.WaitForOffer(identity.SpaceId, identity.UserId, identity.ConnectorId,
                identity.CredentialStamp, body.Build, body.Session, body.Wait, context.RequestAborted,
                new CellularPreferences(body.AnnounceAsAi, body.AskBeforeContinuing));
            if (offer is not null && !await ConnectorBearer.IsCurrent(context.User, context))
            {
                return Results.Unauthorized();
            }

            return offer is null ? Results.NoContent() : Results.Ok(offer);
        }).WithBodyLimit(RequestLimits.Account).WithName("PollCellularCalls");

        cellular.MapGet("/call", (HttpContext context, CellularEndpoint endpoint, VoiceService voice) =>
            endpoint.Connect(context, voice, true)).WithName("ConnectBotCellularCall");

        cellular.MapGet("/media", (HttpContext context, CellularEndpoint endpoint, VoiceService voice) =>
            endpoint.Connect(context, voice)).WithName("ConnectCellularMedia");
    }

    #endregion

    #region Internal Methods

    internal CellularOffer? Offer(ConnectorIdentity identity)
    {
        var grant = configuration.GetSection("Drover:Cellular");
        var now = time.GetUtcNow();
        if (!deployment.Value.Rules.AllowPhoneCalls || grant["Enabled"] != "true"
            || !Guid.TryParse(grant["SpaceId"], out var space) || space != identity.SpaceId
            || !Guid.TryParse(grant["UserId"], out var user) || user != identity.UserId
            || !Guid.TryParse(grant["ConnectorId"], out var device) || device != identity.ConnectorId
            || !Guid.TryParse(grant["RequestId"], out var request) || request == Guid.Empty
            || !Guid.TryParse(grant["ConnectionId"], out var connection) || connection == Guid.Empty
            || grant["Model"] is not { Length: > 0 and <= 256 } model || model.Any(char.IsControl)
            || grant["Voice"] is not { Length: > 0 and <= 128 } voice || voice.Any(char.IsControl)
            || grant["VerifiedBuild"] is not { Length: > 0 and <= 256 } fingerprint
            || grant["Destination"] is not { } number || !PhoneNumberRules.IsValidE164(number)
            || PhoneNumberRules.IsEmergencyOrPremiumRate(number)
            || !DateTimeOffset.TryParseExact(grant["ExpiresAt"], "O", CultureInfo.InvariantCulture, DateTimeStyles.None, out var expires)
            || expires <= now || expires > now.AddMinutes(10)
            || grant["Ledger"] is not { } ledger || !Path.IsPathFullyQualified(ledger) || !Directory.Exists(ledger))
        {
            return null;
        }

        return new CellularOffer(request, device, space, connection, model, voice, number, fingerprint, expires);
    }

    internal bool Consume(CellularOffer offer)
    {
        var ledger = configuration["Drover:Cellular:Ledger"];
        if (ledger is null || !Path.IsPathFullyQualified(ledger))
        {
            return false;
        }

        try
        {
            using var receipt = new FileStream(Path.Combine(ledger, $"{offer.RequestId:N}.used"), FileMode.CreateNew, FileAccess.Write, FileShare.None);
            return true;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            logger.LogWarning("Cellular authorization was previously consumed or could not be recorded.");
            return false;
        }
    }

    #endregion

    #region Private Methods

    private CellularOffer? ForRequest(HttpContext context) =>
        context.User.TryReadIdentity(out var identity) ? Offer(identity) : null;

    private bool Current(HttpContext context, CellularOffer offer) =>
        offer.FromBot ? calls?.Current(offer) == true : ForRequest(context) == offer;

    private async Task Connect(HttpContext context, VoiceService voice, bool fromBot = false)
    {
        if (!context.WebSockets.IsWebSocketRequest || !context.User.TryReadIdentity(out var identity))
        {
            context.Response.StatusCode = StatusCodes.Status403Forbidden;
            return;
        }

        var offer = fromBot
            ? calls?.Pending(identity.SpaceId, identity.UserId, identity.ConnectorId, identity.CredentialStamp)
            : Offer(identity);
        if (offer is null || !busy.TryAdd(identity.ConnectorId, 0))
        {
            context.Response.StatusCode = StatusCodes.Status403Forbidden;
            return;
        }

        try
        {
            using var socket = await context.WebSockets.AcceptWebSocketAsync();
            using var ending = CancellationTokenSource.CreateLinkedTokenSource(context.RequestAborted);
            var rules = deployment.Value.Rules;
            var duration = TimeSpan.FromMinutes(Math.Min(rules.MaxPhoneCallMinutes, rules.MaxCallMinutes));
            var remaining = offer.ExpiresAt - time.GetUtcNow();
            if (remaining <= TimeSpan.Zero || duration <= TimeSpan.Zero)
            {
                return;
            }

            ending.CancelAfter(remaining < duration ? remaining : duration);
            await Serve(context, voice, offer, socket, ending);
        }
        catch (Exception error) when (error is WebSocketException or IOException or OperationCanceledException or JsonException or TimeoutException or InvalidDataException or ModelProviderException)
        {
            logger.LogInformation("Cellular media ended before normal shutdown.");
        }
        finally
        {
            busy.TryRemove(identity.ConnectorId, out _);
        }
    }

    private async Task Serve(HttpContext context, VoiceService voice, CellularOffer offer, WebSocket socket, CancellationTokenSource ending)
    {
        var token = ending.Token;
        using var setup = CancellationTokenSource.CreateLinkedTokenSource(token);
        setup.CancelAfter(TimeSpan.FromSeconds(10));
        var buffer = new byte[4096];
        var received = await socket.ReceiveAsync(buffer.AsMemory(), setup.Token);
        if (!received.EndOfMessage || received.MessageType != WebSocketMessageType.Text
            || JsonSerializer.Deserialize<CellularOffer>(buffer.AsSpan(0, received.Count), JsonSerializerOptions.Web) != offer
            || !context.User.TryReadIdentity(out var identity)
            || !await voice.CanOpenCellular(identity.SpaceId, identity.UserId,
                new VoiceChoice(offer.ConnectionId, offer.Model, offer.Voice), setup.Token)
            || !await ConnectorBearer.IsCurrent(context.User, context))
        {
            return;
        }

        PlacePhoneCallRequest? request = null;
        if (offer.FromBot)
        {
            request = await calls!.Claim(offer, setup.Token);
            if (request is null)
            {
                return;
            }
        }
        else if (ForRequest(context) != offer || !Consume(offer))
        {
            return;
        }

        var guard = Watch(context, offer, ending);
        var failed = true;
        try
        {
            await StreamCall(context, voice, identity, offer, request, socket, setup, token);
            failed = false;
        }
        finally
        {
            if (offer.FromBot)
            {
                calls!.Finish(offer, failed);
            }

            await ending.CancelAsync();
            await guard;
            socket.Abort();
        }
    }

    private async Task StreamCall(
        HttpContext context,
        VoiceService voice,
        ConnectorIdentity identity,
        CellularOffer offer,
        PlacePhoneCallRequest? request,
        WebSocket socket,
        CancellationTokenSource setup,
        CancellationToken token)
    {
        var choice = new VoiceChoice(offer.ConnectionId, offer.Model, offer.Voice);
        var preferences = calls?.Preferences(identity.ConnectorId) ?? default;
        var announceAsAi = ResolveAnnounceAsAi(context.Request.Headers["Drover-Announce-As-Ai"], preferences.AnnounceAsAi);
        if (request is not null)
        {
            // Set up the Live connection before dialing, but hold the greeting until Telecom confirms answer.
            var priorConsent = ResolvePriorConsent(context.Request.Headers["Drover-Prior-Consent"], preferences.AskBeforeContinuing);
            var prepared = await voice.OpenCellular(identity.SpaceId, identity.UserId, choice, setup.Token,
                request, priorConsent, announceAsAi);
            await using var live = prepared.Value;
            if (live is null || !await calls!.StillAllowed(offer, setup.Token)
                || !await ConnectorBearer.IsCurrent(context.User, context)
                || !await Dial(context, offer, socket, setup))
            {
                return;
            }

            var answered = time.GetTimestamp();
            using var media = CancellationTokenSource.CreateLinkedTokenSource(token);
            using var firstFrame = new CancellationTokenSource(TimeSpan.FromSeconds(5), time);
            using var deadline = firstFrame.Token.Register(media.Cancel);
            await live.BeginConversation(media.Token);
            await socket.SendAsync(new byte[] { 4 }, WebSocketMessageType.Binary, true, media.Token);
            calls.Connected(offer);
            var speaking = false;
            await CellularMedia.Run(socket, live, media.Token, turn => calls.Append(offer, turn), () =>
            {
                speaking = true;
                firstFrame.CancelAfter(Timeout.InfiniteTimeSpan);
                logger.LogInformation("Cellular first audio sent {ElapsedMs} ms after active confirmation",
                    (long)time.GetElapsedTime(answered).TotalMilliseconds);
            }, () =>
            {
                var guidance = calls.TakeGuidance(offer);
                return guidance is null || announceAsAi ? guidance : VoiceService.SanitizeCellularGuidance(guidance);
            }, allowDisconnect: true);
            if (!speaking)
            {
                throw new IOException("The Live session ended before sending audio.");
            }

            return;
        }

        if (await Dial(context, offer, socket, setup))
        {
            var result = await voice.OpenCellular(identity.SpaceId, identity.UserId, choice, setup.Token,
                announceAsAi: announceAsAi);
            await using var session = result.Value;
            if (session is not null)
            {
                await socket.SendAsync(new byte[] { 4 }, WebSocketMessageType.Binary, true, token);
                await CellularMedia.Run(socket, session, token);
            }
        }
    }

    private static bool ResolveAnnounceAsAi(StringValues header, bool? polled)
    {
        if (SingleHeader(header) is { } value)
        {
            if (string.Equals(value, "off", StringComparison.OrdinalIgnoreCase))
            {
                return false;
            }

            if (string.Equals(value, "on", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }

        return polled ?? true;
    }

    private static bool ResolvePriorConsent(StringValues header, bool? polledAskBeforeContinuing)
    {
        if (SingleHeader(header) is { } value)
        {
            if (string.Equals(value, "confirmed", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }

            if (string.Equals(value, "ask", StringComparison.OrdinalIgnoreCase))
            {
                return false;
            }
        }

        return polledAskBeforeContinuing is false;
    }

    private static string? SingleHeader(StringValues header) =>
        header is [var raw] && raw?.Trim() is { Length: > 0 } trimmed ? trimmed : null;

    private async Task<bool> Dial(HttpContext context, CellularOffer offer, WebSocket socket, CancellationTokenSource setup)
    {
        var buffer = new byte[1];
        await socket.SendAsync(new byte[] { 2 }, WebSocketMessageType.Binary, true, setup.Token);
        setup.CancelAfter(TimeSpan.FromSeconds(60));
        var active = await socket.ReceiveAsync(buffer.AsMemory(), setup.Token);
        setup.CancelAfter(TimeSpan.FromSeconds(10));
        return active.EndOfMessage && active.MessageType == WebSocketMessageType.Binary && active.Count == 1
            && buffer[0] == 3 && Current(context, offer) && await ConnectorBearer.IsCurrent(context.User, context);
    }

    private async Task Watch(HttpContext context, CellularOffer offer, CancellationTokenSource ending)
    {
        try
        {
            while (!ending.IsCancellationRequested)
            {
                await Task.Delay(TimeSpan.FromSeconds(2), time, ending.Token);
                if (!Current(context, offer) || !await ConnectorBearer.IsCurrent(context.User, context)
                    || (offer.FromBot && !await calls!.StillAllowed(offer, ending.Token)))
                {
                    return;
                }
            }
        }
        catch (OperationCanceledException) when (ending.IsCancellationRequested)
        {
            logger.LogDebug("Cellular authorization watch ended.");
        }
        finally
        {
            await ending.CancelAsync();
        }
    }

    #endregion
}
