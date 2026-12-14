namespace Drover.Server.Voice;

/// <summary>One explicit, short-lived operator grant. No phone number, voice or tenant comes from the media socket.</summary>
internal sealed class CellularEndpoint(
    IConfiguration configuration,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time,
    ILogger<CellularEndpoint> logger)
{
    #region Private Fields

    private int busy;

    #endregion

    #region Public Methods

    public static void Map(RouteGroupBuilder authenticated)
    {
        authenticated.MapGet("/cellular/v1/offer", (HttpContext context, CellularEndpoint endpoint) =>
        {
            context.Response.Headers.CacheControl = "no-store";
            return endpoint.ForRequest(context) is { } offer ? Results.Ok(offer) : Results.NotFound();
        }).WithName("GetCellularOffer");

        authenticated.MapGet("/cellular/v1/media", (HttpContext context, CellularEndpoint endpoint, VoiceService voice) =>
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
        context.Request.IsHttps && !context.Request.Headers.ContainsKey("Origin")
        && context.User.TryReadIdentity(out var identity) ? Offer(identity) : null;

    private async Task Connect(HttpContext context, VoiceService voice)
    {
        if (!context.WebSockets.IsWebSocketRequest || ForRequest(context) is not { } offer
            || Interlocked.CompareExchange(ref busy, 1, 0) != 0)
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
            var guard = Watch(context, offer, ending);
            try
            {
                await Serve(context, voice, offer, socket, ending.Token);
            }
            finally
            {
                await ending.CancelAsync();
                await guard;
                socket.Abort();
            }
        }
        catch (Exception error) when (error is WebSocketException or IOException or OperationCanceledException or JsonException or TimeoutException or InvalidDataException or ModelProviderException)
        {
            logger.LogInformation("Cellular media ended before normal shutdown.");
        }
        finally
        {
            Volatile.Write(ref busy, 0);
        }
    }

    private async Task Serve(HttpContext context, VoiceService voice, CellularOffer offer, WebSocket socket, CancellationToken token)
    {
        using var setup = CancellationTokenSource.CreateLinkedTokenSource(token);
        setup.CancelAfter(TimeSpan.FromSeconds(10));
        var buffer = new byte[4096];
        var received = await socket.ReceiveAsync(buffer.AsMemory(), setup.Token);
        if (!received.EndOfMessage || received.MessageType != WebSocketMessageType.Text
            || JsonSerializer.Deserialize<CellularOffer>(buffer.AsSpan(0, received.Count), JsonSerializerOptions.Web) != offer
            || !context.User.TryReadIdentity(out var identity)
            || !await voice.CanOpenCellular(identity.SpaceId, identity.UserId,
                new VoiceChoice(offer.ConnectionId, offer.Model, offer.Voice), setup.Token)
            || ForRequest(context) != offer || !Consume(offer))
        {
            return;
        }

        await socket.SendAsync(new byte[] { 2 }, WebSocketMessageType.Binary, true, setup.Token);
        setup.CancelAfter(TimeSpan.FromSeconds(60));
        var active = await socket.ReceiveAsync(buffer.AsMemory(), setup.Token);
        if (!active.EndOfMessage || active.MessageType != WebSocketMessageType.Binary || active.Count != 1 || buffer[0] != 3
            || ForRequest(context) != offer
            || !await ConnectorBearer.IsCurrent(context.User, context))
        {
            return;
        }

        setup.CancelAfter(TimeSpan.FromSeconds(10));
        var result = await voice.OpenCellular(identity.SpaceId, identity.UserId,
            new VoiceChoice(offer.ConnectionId, offer.Model, offer.Voice), setup.Token);
        if (result.Value is not { } session)
        {
            return;
        }

        await using (session)
        {
            setup.CancelAfter(Timeout.InfiniteTimeSpan);
            await socket.SendAsync(new byte[] { 4 }, WebSocketMessageType.Binary, true, token);
            await CellularMedia.Run(socket, session, token);
        }
    }

    private async Task Watch(HttpContext context, CellularOffer offer, CancellationTokenSource ending)
    {
        try
        {
            while (!ending.IsCancellationRequested)
            {
                await Task.Delay(TimeSpan.FromSeconds(2), time, ending.Token);
                if (ForRequest(context) != offer || !await ConnectorBearer.IsCurrent(context.User, context))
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
