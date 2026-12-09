var builder = Host.CreateApplicationBuilder(args);
var read = (string name) => Environment.GetEnvironmentVariable(name);
var addresses = GateAddresses.FromEnvironment(read);
builder.Services.AddSingleton(addresses);
builder.Services.AddSingleton(GateSettings.FromEnvironment(read));
builder.Services.AddSingleton(provider =>
{
    var (host, port) = Split(addresses.Upstream);

    return new GateServer(
        provider.GetRequiredService<GateSettings>(),
        async cancellationToken =>
        {
            var socket = new Socket(SocketType.Stream, ProtocolType.Tcp) { NoDelay = true };

            try
            {
                await socket.ConnectAsync(host, port, cancellationToken);

                return new NetworkStream(socket, ownsSocket: true);
            }
            catch
            {
                socket.Dispose();
                throw;
            }
        },
        provider.GetRequiredService<ILogger<GateServer>>());
});
builder.Services.AddHostedService<GateService>();

await builder.Build().RunAsync();

static (string Host, int Port) Split(string endpoint)
{
    var colon = endpoint.LastIndexOf(':');

    return (endpoint[..colon], int.Parse(endpoint[(colon + 1)..], CultureInfo.InvariantCulture));
}
