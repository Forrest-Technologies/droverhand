namespace Drover.Adapters.LiveAvatars;

/// <summary>Collects the provider's STUN and TURN candidates before the single, non-trickled SDP offer.</summary>
internal static class SimliIce
{
    #region Public Methods

    public static async Task Gather(
        SimliRestClient api, PeerConnection peer, Func<IPAddress, bool> allowAddress, ILogger logger,
        CancellationToken cancellationToken)
    {
        using var gathering = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        gathering.CancelAfter(TimeSpan.FromSeconds(4));
        try
        {
            var servers = await api.GetIceServersComposeIceGetAsync(cancellationToken: gathering.Token);
            var resolution = new IceServerResolutionOptions
            {
                EndpointFilter = endpoint => allowAddress(endpoint.Address),
            };
            await Task.WhenAll(servers.Take(7).Select(server => GatherCandidate(
                peer, server.Urls, server.Username, server.Credential, resolution, logger, gathering.Token)));
        }
        catch (Exception failure) when (!cancellationToken.IsCancellationRequested
            && failure is SimliApiException or HttpRequestException or IOException or JsonException
                or OperationCanceledException)
        {
            logger.LogDebug("Simli ICE discovery failed ({Reason})", failure.GetType().Name);
        }

        cancellationToken.ThrowIfCancellationRequested();
        peer.CompleteGathering();
    }

    #endregion

    #region Private Methods

    private static async Task GatherCandidate(
        PeerConnection peer, string? url, string? username, string? credential,
        IceServerResolutionOptions resolution, ILogger logger, CancellationToken cancellationToken)
    {
        if (!IceServerUri.TryParse(url, out var server) || server is not { SupportsGathering: true })
        {
            return;
        }

        try
        {
            if (!server.IsTurn)
            {
                await peer.GatherServerReflexiveCandidateAsync(server, resolution, cancellationToken: cancellationToken);
            }
            else if (username is { Length: > 0 } && credential is { Length: > 0 })
            {
                await peer.GatherRelayCandidateAsync(server, new TurnCredentials(username, credential), resolution,
                    cancellationToken: cancellationToken);
            }
        }
        catch (Exception failure) when (failure is SocketException or IOException or InvalidDataException
            or TimeoutException or ArgumentException or InvalidOperationException or CryptographicException
            or AuthenticationException)
        {
            logger.LogDebug("A Simli ICE server was unavailable ({Reason})", failure.GetType().Name);
        }
    }

    #endregion
}
