namespace Drover.Adapters.LiveAvatars;

/// <summary>Collects the provider's STUN and TURN candidates before the single, non-trickled SDP offer.</summary>
internal static class SimliIce
{
    #region Constants

    private static readonly TimeSpan totalGatherBudget = TimeSpan.FromSeconds(4);

    // Once at least one server has answered, slow or unreachable servers only get a brief grace window. The call
    // waits for this before it can show a face, and one working candidate is enough to reach the provider's relay.
    private static readonly TimeSpan postSuccessGrace = TimeSpan.FromMilliseconds(150);

    #endregion

    #region Public Methods

    public static async Task Gather(
        SimliRestClient api, PeerConnection peer, Func<IPAddress, bool> allowAddress, ILogger logger,
        CancellationToken cancellationToken)
    {
        using var gathering = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        gathering.CancelAfter(totalGatherBudget);
        var gatheredAny = 0;
        try
        {
            var servers = await api.GetIceServersComposeIceGetAsync(cancellationToken: gathering.Token);
            var resolution = new IceServerResolutionOptions
            {
                EndpointFilter = endpoint => allowAddress(endpoint.Address),
                ResolveTimeout = TimeSpan.FromSeconds(1),
                GatherTimeout = TimeSpan.FromSeconds(2),
            };
            await Task.WhenAll(servers.Take(7).Select(server => GatherCandidate(
                peer,
                server.Urls,
                server.Username,
                server.Credential,
                resolution,
                () =>
                {
                    if (Interlocked.Exchange(ref gatheredAny, 1) == 0)
                    {
                        gathering.CancelAfter(postSuccessGrace);
                    }
                },
                logger,
                gathering.Token)));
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
        IceServerResolutionOptions resolution, Action onCandidate, ILogger logger, CancellationToken cancellationToken)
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
                onCandidate();
            }
            else if (username is { Length: > 0 } && credential is { Length: > 0 })
            {
                await peer.GatherRelayCandidateAsync(server, new TurnCredentials(username, credential), resolution,
                    cancellationToken: cancellationToken);
                onCandidate();
            }
        }
        catch (Exception failure) when (failure is SocketException or IOException or InvalidDataException
            or TimeoutException or ArgumentException or InvalidOperationException or CryptographicException
            or AuthenticationException or OperationCanceledException)
        {
            logger.LogDebug("A Simli ICE server was unavailable ({Reason})", failure.GetType().Name);
        }
    }

    #endregion
}
