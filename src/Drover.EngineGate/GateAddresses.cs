namespace Drover.EngineGate;

/// <summary>Who may connect: the addresses of the names the operator listed (the compose service name of the server), asked again every half minute.</summary>
internal sealed class GateAddresses(string[] names, int port, string upstream)
{
    #region Private Fields

    private static readonly TimeSpan remember = TimeSpan.FromSeconds(30);

    private readonly Lock gate = new();

    private HashSet<IPAddress> known = [];

    private DateTimeOffset asked = DateTimeOffset.MinValue;

    #endregion

    #region Properties

    public int Port { get; } = port;

    /// <summary>The socket proxy this gate sends requests to, as <c>host:port</c>.</summary>
    public string Upstream { get; } = upstream;

    #endregion

    #region Public Methods

    public static GateAddresses FromEnvironment(Func<string, string?> read) =>
        new(
            (read("DROVER_GATE_ALLOW_FROM") ?? "drover").Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries),
            int.TryParse(read("DROVER_GATE_PORT"), NumberStyles.None, CultureInfo.InvariantCulture, out var port) && port is > 0 and <= 65535 ? port : 2375,
            read("DROVER_GATE_UPSTREAM") ?? "docker-proxy:2375");

    public async Task<bool> IsAllowed(IPEndPoint? peer, CancellationToken cancellationToken)
    {
        if (peer is null)
        {
            return false;
        }

        var address = peer.Address.IsIPv4MappedToIPv6 ? peer.Address.MapToIPv4() : peer.Address;
        bool stale;

        lock (gate)
        {
            stale = DateTimeOffset.UtcNow - asked > remember;
        }

        if (stale)
        {
            await Refresh(cancellationToken);
        }

        lock (gate)
        {
            return known.Contains(address);
        }
    }

    #endregion

    #region Private Methods

    private async Task Refresh(CancellationToken cancellationToken)
    {
        HashSet<IPAddress> found = [];

        foreach (var name in names)
        {
            try
            {
                foreach (var address in await Dns.GetHostAddressesAsync(name, cancellationToken))
                {
                    _ = found.Add(address.IsIPv4MappedToIPv6 ? address.MapToIPv4() : address);
                }
            }
#pragma warning disable DRV0005
            catch (SocketException)
            {
                // The name is not there yet: nobody is allowed on its account.
            }
#pragma warning restore DRV0005
        }

        lock (gate)
        {
            known = found;
            asked = DateTimeOffset.UtcNow;
        }
    }

    #endregion
}
