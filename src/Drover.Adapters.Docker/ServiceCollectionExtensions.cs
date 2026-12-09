namespace Drover.Adapters.Docker;

public static class ServiceCollectionExtensions
{
    #region Public Methods

    /// <summary>
    /// Registers the Docker sandbox provider. Nothing here calls Docker: an engine that is down is a status sentence
    /// and a refusal at use, not a server that will not start. A malformed endpoint stops the server, naming the setting.
    /// </summary>
    /// <param name="services">The service collection.</param>
    /// <param name="configure">Reads the Docker settings.</param>
    /// <param name="tcpHandler">
    /// Builds the handler for an endpoint that is an address, so the server's outbound connection check applies to
    /// it. A local socket path is not an outbound network connection, so it is connected here.
    /// </param>
    public static IServiceCollection AddDockerSandboxProvider(
        this IServiceCollection services,
        Action<DockerOptions> configure,
        Func<IServiceProvider, HttpMessageHandler> tcpHandler)
    {
        DockerOptions settings = new();
        configure(settings);
        settings.Validate();

        services.AddOptions<DockerOptions>().Configure(configure);
        services.TryAddSingleton(TimeProvider.System);

        services.AddHttpClient(DockerSandboxProvider.ClientName, (provider, client) =>
            {
                client.BaseAddress = DockerEndpoint.Parse(provider.GetRequiredService<IOptions<DockerOptions>>().Value.Endpoint).BaseAddress;
                client.Timeout = Timeout.InfiniteTimeSpan;
            })
            .ConfigurePrimaryHttpMessageHandler(provider =>
            {
                var endpoint = DockerEndpoint.Parse(provider.GetRequiredService<IOptions<DockerOptions>>().Value.Endpoint);

                return endpoint.SocketPath is { } path ? UnixSocketHandler(path) : tcpHandler(provider);
            });

        services.AddSingleton<IExecConnector>(provider =>
            new SocketExecConnector(DockerEndpoint.Parse(provider.GetRequiredService<IOptions<DockerOptions>>().Value.Endpoint)));
        services.AddSingleton(provider => new DockerSandboxProvider(
            provider.GetRequiredService<IHttpClientFactory>(),
            provider.GetRequiredService<IExecConnector>(),
            provider.GetRequiredService<IOptions<DockerOptions>>(),
            provider.GetRequiredService<TimeProvider>(),
            provider.GetRequiredService<ILogger<DockerSandboxProvider>>()));
        services.AddSingleton<ISandboxProvider>(provider => provider.GetRequiredService<DockerSandboxProvider>());
        services.AddSingleton<ISandboxReadiness>(provider => provider.GetRequiredService<DockerSandboxProvider>());

        return services;
    }

    #endregion

    #region Private Methods

#pragma warning disable RS0030
    private static SocketsHttpHandler UnixSocketHandler(string path) =>
        new() { UseProxy = false, ConnectCallback = (_, token) => ConnectUnix(path, token) };
#pragma warning restore RS0030

    private static async ValueTask<Stream> ConnectUnix(string path, CancellationToken cancellationToken)
    {
        var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);

        try
        {
            await socket.ConnectAsync(new UnixDomainSocketEndPoint(path), cancellationToken);

            return new NetworkStream(socket, ownsSocket: true);
        }
        catch
        {
            socket.Dispose();
            throw;
        }
    }

    #endregion
}
