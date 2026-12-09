namespace Drover.Server.Sandboxes;

/// <summary>
/// The second listener in the server process that sandboxes send their web traffic through. It accepts connections on
/// its own port, optionally behind TLS, and hands each to <see cref="EgressProxy"/>, which authenticates the sandbox
/// and applies its network rules. It serves no application route. Off unless the settings or the Docker provider turn
/// it on.
/// </summary>
public sealed class CredentialBrokerListener(
    EgressProxy proxy,
    EgressUsage usage,
    IOptions<CredentialBrokerOptions> settings,
    TimeProvider time,
    ILogger<CredentialBrokerListener> logger) : BackgroundService
{
    #region Private Fields

    private static readonly TimeSpan pruneEvery = TimeSpan.FromMinutes(5);

    #endregion

    #region Protected Methods

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        var options = settings.Value;
        var certificate = LoadCertificate(options);
        var listener = new TcpListener(IPAddress.Any, options.Port);
        listener.Start();
        logger.LogInformation(
            "The egress proxy for sandboxes is listening on port {Port} ({Transport})",
            ((IPEndPoint)listener.LocalEndpoint).Port,
            certificate is null ? "plain HTTP" : "TLS");
        using var pruning = new PeriodicTimer(pruneEvery, time);
        var pruneTask = Prune(pruning, stoppingToken);

        try
        {
            while (!stoppingToken.IsCancellationRequested)
            {
                var accepted = await listener.AcceptTcpClientAsync(stoppingToken);
                _ = Handle(accepted, certificate, stoppingToken);
            }
        }
        catch (OperationCanceledException)
        {
            logger.LogDebug("The egress proxy is stopping");
        }
        finally
        {
            listener.Stop();
            certificate?.Dispose();
            await pruneTask;
        }
    }

    #endregion

    #region Private Methods

    private async Task Handle(TcpClient accepted, X509Certificate2? certificate, CancellationToken stoppingToken)
    {
        using (accepted)
        {
            try
            {
                accepted.NoDelay = true;
                var peer = (accepted.Client.RemoteEndPoint as IPEndPoint)?.Address.ToString() ?? "-";
                Stream stream = accepted.GetStream();

                if (certificate is not null)
                {
                    var tls = new SslStream(stream);
                    await tls.AuthenticateAsServerAsync(certificate);
                    stream = tls;
                }

                await using (stream)
                {
                    await proxy.Serve(stream, peer, stoppingToken);
                }
            }
            catch (Exception failure) when (failure is not OperationCanceledException)
            {
                // A client that cannot finish TLS, or leaves at once. Only the kind: nothing from the connection is logged.
                logger.LogDebug("An egress connection ended before it was served: {Failure}", failure.GetType().Name);
            }
        }
    }

    private async Task Prune(PeriodicTimer timer, CancellationToken stoppingToken)
    {
        try
        {
            while (await timer.WaitForNextTickAsync(stoppingToken))
            {
                usage.Prune();
            }
        }
        catch (OperationCanceledException)
        {
            logger.LogDebug("The egress usage pruning is stopping");
        }
    }

    private static X509Certificate2? LoadCertificate(CredentialBrokerOptions options)
    {
        if (string.IsNullOrWhiteSpace(options.CertificatePath))
        {
            return null;
        }

        var loaded = string.IsNullOrWhiteSpace(options.CertificateKeyPath)
            ? X509Certificate2.CreateFromPemFile(options.CertificatePath)
            : X509Certificate2.CreateFromPemFile(options.CertificatePath, options.CertificateKeyPath);

        // A PEM key loaded this way is ephemeral, which SslStream cannot use on every platform.
        using (loaded)
        {
            return X509CertificateLoader.LoadPkcs12(loaded.Export(X509ContentType.Pfx), null);
        }
    }

    #endregion
}
