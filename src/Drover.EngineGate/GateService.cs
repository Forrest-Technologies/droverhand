namespace Drover.EngineGate;

/// <summary>Listens for the Drover server and hands each connection to <see cref="GateServer"/>. Holds no secret and publishes no port.</summary>
internal sealed class GateService(GateServer server, GateAddresses addresses, ILogger<GateService> logger) : BackgroundService
{
    #region Constants

    private const int MaxConnections = 256;

    #endregion

    #region Protected Methods

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var listener = new TcpListener(IPAddress.Any, addresses.Port);
        listener.Start();
        logger.LogInformation("The docker gate is listening on port {Port}", addresses.Port);
        using var slots = new SemaphoreSlim(MaxConnections);

        try
        {
            while (!stoppingToken.IsCancellationRequested)
            {
                var socket = await listener.AcceptSocketAsync(stoppingToken);

                if (!await addresses.IsAllowed(socket.RemoteEndPoint as IPEndPoint, stoppingToken) || !await slots.WaitAsync(0, stoppingToken))
                {
                    logger.LogWarning("The docker gate dropped a connection from an address it does not serve");
                    socket.Dispose();

                    continue;
                }

                _ = Handle(socket, slots, stoppingToken);
            }
        }
#pragma warning disable DRV0005
        catch (OperationCanceledException)
        {
            logger.LogInformation("The docker gate is stopping");
        }
#pragma warning restore DRV0005
    }

    #endregion

    #region Private Methods

    private async Task Handle(Socket socket, SemaphoreSlim slots, CancellationToken stoppingToken)
    {
        try
        {
            using (socket)
            {
                socket.NoDelay = true;
                await using var stream = new NetworkStream(socket, ownsSocket: false);
                await server.Serve(stream, (socket.RemoteEndPoint as IPEndPoint)?.Address.ToString() ?? "-", stoppingToken);
                await GateServer.Finish(socket, stoppingToken);
            }
        }
        finally
        {
            _ = slots.Release();
        }
    }

    #endregion
}
