namespace Drover.Server.Sandboxes;

/// <summary>
/// Drover's egress proxy for sandboxes: what one accepted connection is allowed to do, and the relay. A sandbox sends
/// its web traffic here with its sandbox id and token as proxy credentials. The proxy then applies the owner bot's
/// network setting (off refuses everything, named hosts allows only those hosts, open allows any host), and in every
/// case refuses a destination whose address is private, loopback, link-local or otherwise not public, checked after the
/// name resolves, with the connection made to the address that was checked.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item>It forwards without reading: <c>CONNECT</c> is a blind tunnel (the proxy never terminates TLS), and a plain
/// <c>http://</c> request has its head rewritten to origin-form and the rest relayed untouched. One request per
/// connection, <c>Connection: close</c>, so nothing is parsed after the head.</item>
/// <item>It is never an open proxy: a request without good credentials gets <c>407</c> and counts against its address;
/// an origin-form request (the server's own address, or any path) is refused; no application route is served here.</item>
/// <item>Each request is one log line with the sandbox id, host, port, bytes and outcome. Never a path, a query string,
/// a header or a body.</item>
/// <item>Connections and bytes per sandbox are the deployment's rules
/// (<see cref="DeploymentPolicy.MaxBrokerConnectionsPerSandbox"/>, <see cref="DeploymentPolicy.MaxBrokerMegabytesPerSandboxPerHour"/>),
/// read at each request, and the idle time and ports are settings.</item>
/// </list>
/// </remarks>
public sealed class EgressProxy(
    Func<Guid, string, CancellationToken, Task<EgressGrant?>> find,
    IOptions<CredentialBrokerOptions> settings,
    IOptions<DeploymentPolicyOptions> deployment,
    EgressUsage usage,
    TimeProvider time,
    ILogger<EgressProxy> logger,
    Func<string, CancellationToken, Task<IPAddress[]>>? resolve = null,
    Func<IPAddress, bool>? isRefused = null,
    Func<IPAddress, int, CancellationToken, ValueTask<Stream>>? connect = null)
{
    #region Private Fields

    private const long Megabyte = 1024 * 1024;

    private static readonly byte[] headEnd = "\r\n\r\n"u8.ToArray();

    private readonly Func<string, CancellationToken, Task<IPAddress[]>> lookup = resolve ?? Dns.GetHostAddressesAsync;

    private readonly Func<IPAddress, bool> refused = isRefused ?? PrivateAddresses.Contains;

    private readonly Func<IPAddress, int, CancellationToken, ValueTask<Stream>> open = connect ?? ConnectTcp;

    private readonly ConcurrentDictionary<string, (long Minute, int Count)> failures = new(StringComparer.Ordinal);

    #endregion

    #region Public Methods

    /// <summary>Serves one connection to its end. Never throws except for cancellation: a failure closes the connection and is logged by kind.</summary>
    public async Task Serve(Stream client, string peer, CancellationToken cancellationToken)
    {
        Guid? sandbox = null;
        var host = "-";
        var port = 0;
        var outcome = "error";
        long up = 0;
        long down = 0;
        var holdsSlot = false;

        try
        {
            using var idle = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            idle.CancelAfter(TimeSpan.FromSeconds(settings.Value.IdleSeconds));

            if (Blocked(peer))
            {
                outcome = "address_blocked";
                await Refuse(client, 429, "Too many failed sign-ins from this address. Try again in a minute.", null, cancellationToken);
                return;
            }

            var (head, leftover) = await ReadHead(client, idle.Token);

            if (head is null)
            {
                outcome = "bad_request";
                await Refuse(client, 400, "This is a proxy for sandboxes. It did not understand the request.", null, cancellationToken);
                return;
            }

            // A client sends its first request without the login and adds it when asked, as browsers and .NET do.
            // Only a login that is wrong counts toward the block: counting the first ask locked out sandboxes in use.
            var credentials = head.Credentials();

            if (credentials is null
                || await find(credentials.Value.SandboxId, credentials.Value.Token, idle.Token) is not { } grant)
            {
                if (credentials is not null)
                {
                    Failed(peer);
                }

                outcome = credentials is null ? "sign_in_asked" : "unauthorized";
                await Refuse(client, 407, "Proxy sign-in required.", "Proxy-Authenticate: Basic realm=\"drover\"", cancellationToken);
                return;
            }

            sandbox = grant.SandboxId;

            if (head.Destination() is not { } destination)
            {
                outcome = "bad_request";
                await Refuse(client, 400, "This is a proxy for sandboxes. It forwards CONNECT and http:// requests only.", null, cancellationToken);
                return;
            }

            (host, port) = destination;

            if (Decide(grant.Network, host, port) is { } reason)
            {
                outcome = reason.Outcome;
                await Refuse(client, 403, reason.Sentence, null, cancellationToken);
                return;
            }

            var rules = deployment.Value.Rules;

            if (!usage.TryOpen(grant.SandboxId, rules.MaxBrokerConnectionsPerSandbox))
            {
                outcome = "limit";
                await Refuse(client, 429, "This sandbox has too many connections open. Wait for one to finish.", "Retry-After: 5", cancellationToken);
                return;
            }

            holdsSlot = true;

            if (usage.BytesInLastHour(grant.SandboxId) >= (long)rules.MaxBrokerMegabytesPerSandboxPerHour * Megabyte)
            {
                outcome = "limit";
                await Refuse(client, 429, "This sandbox has moved as much data as this server allows in an hour.", "Retry-After: 60", cancellationToken);
                return;
            }

            var (upstream, failure) = await Connect(host, port, idle.Token);

            if (upstream is null)
            {
                outcome = failure;
                await Refuse(client, failure == "blocked_address" ? 403 : 502, ConnectSentence(failure, host), null, cancellationToken);
                return;
            }

            await using (upstream)
            {
                if (head.Method.Equals("CONNECT", StringComparison.Ordinal))
                {
                    await client.WriteAsync("HTTP/1.1 200 Connection established\r\n\r\n"u8.ToArray(), cancellationToken);
                    await upstream.WriteAsync(leftover, cancellationToken);
                }
                else
                {
                    await upstream.WriteAsync(head.ForwardedHead(), cancellationToken);
                    await upstream.WriteAsync(leftover, cancellationToken);
                }

                (up, down, outcome) = await Relay(client, upstream, grant.SandboxId, idle, cancellationToken);
            }
        }
#pragma warning disable DRV0005
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            outcome = "idle";
        }
#pragma warning restore DRV0005
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is IOException or SocketException or ObjectDisposedException or AuthenticationException)
        {
            outcome = "closed";
        }
#pragma warning restore DRV0005
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            // Only the kind of failure: its text could hold what a sandbox or the database sent.
            outcome = "error";
            logger.LogWarning("The egress proxy failed a connection: {Failure}", failure.GetType().Name);
        }
        finally
        {
            if (holdsSlot && sandbox is { } id)
            {
                usage.Close(id);
            }

            logger.LogInformation(
                "Egress {Outcome} sandbox {SandboxId} host {Host} port {Port} up {Up} down {Down}",
                outcome,
                sandbox?.ToString("D") ?? "-",
                host,
                port,
                up,
                down);
        }
    }

    #endregion

    #region Rules

    /// <summary>Null when the network rules allow the destination, otherwise why not.</summary>
    private (string Outcome, string Sentence)? Decide(NetworkPolicy network, string host, int port)
    {
        if (!settings.Value.AllowedPorts().Contains(port))
        {
            return ("port", $"This proxy does not forward to port {port}.");
        }

        return network.Access switch
        {
            NetworkAccess.Off => ("network_off", "This sandbox's network is off."),
            NetworkAccess.Allowlist when !HostAllowed(network.AllowedHosts, host) =>
                ("not_listed", $"{host} is not one of this sandbox's allowed hosts."),
            NetworkAccess.Allowlist or NetworkAccess.Open => null,
            _ => ("network_off", "This sandbox's network is off."),
        };
    }

    /// <summary>A listed name matches itself; <c>*.example.com</c> matches any name under example.com, not example.com itself.</summary>
    private static bool HostAllowed(IReadOnlyList<string> allowed, string host) =>
        allowed.Any(entry => entry.StartsWith("*.", StringComparison.Ordinal)
            ? host.EndsWith(entry[1..], StringComparison.Ordinal) && host.Length > entry.Length - 1
            : host.Equals(entry, StringComparison.Ordinal));

    #endregion

    #region Connecting

    /// <summary>
    /// Resolves the name, refuses it when any address is not public, and connects to an address that was checked, so a
    /// second lookup cannot return a different answer.
    /// </summary>
    private async Task<(Stream? Stream, string Failure)> Connect(string host, int port, CancellationToken cancellationToken)
    {
        IPAddress[] addresses;

        try
        {
            addresses = IPAddress.TryParse(host, out var literal) ? [literal] : await lookup(host, cancellationToken);
        }
#pragma warning disable DRV0005
        catch (SocketException)
        {
            return (null, "unresolved");
        }
#pragma warning restore DRV0005

        if (addresses.Length == 0)
        {
            return (null, "unresolved");
        }

        if (addresses.Any(refused))
        {
            return (null, "blocked_address");
        }

        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(TimeSpan.FromSeconds(settings.Value.ConnectSeconds));

        foreach (var address in addresses)
        {
            try
            {
                return (await open(address, port, timeout.Token), string.Empty);
            }
#pragma warning disable DRV0005
            catch (Exception failure) when (failure is SocketException or IOException || (failure is OperationCanceledException && !cancellationToken.IsCancellationRequested))
            {
                // Try the next address: a machine without IPv6 refuses that socket, as a closed port does.
            }
#pragma warning restore DRV0005
        }

        return (null, "unreachable");
    }

    private static string ConnectSentence(string failure, string host) =>
        failure switch
        {
            "blocked_address" => $"{host} resolves to an address this proxy does not reach: private, loopback, link-local or reserved.",
            "unresolved" => $"{host} could not be found.",
            _ => $"{host} could not be reached.",
        };

    private static async ValueTask<Stream> ConnectTcp(IPAddress address, int port, CancellationToken cancellationToken)
    {
        var socket = new Socket(address.AddressFamily, SocketType.Stream, ProtocolType.Tcp) { NoDelay = true };

        try
        {
            await socket.ConnectAsync(new IPEndPoint(address, port), cancellationToken);

            return new NetworkStream(socket, ownsSocket: true);
        }
        catch
        {
            socket.Dispose();
            throw;
        }
    }

    #endregion

    #region Relay

    /// <summary>
    /// Copies both ways until the upstream side ends, the client leaves, the connection is idle, or the sandbox's bytes
    /// reach the hourly limit. The client ending its half only ends what it sends: the answer is still on its way.
    /// </summary>
    private async Task<(long Up, long Down, string Outcome)> Relay(
        Stream client,
        Stream upstream,
        Guid sandboxId,
        CancellationTokenSource idle,
        CancellationToken cancellationToken)
    {
        var limit = (long)deployment.Value.Rules.MaxBrokerMegabytesPerSandboxPerHour * Megabyte;
        var idleFor = TimeSpan.FromSeconds(settings.Value.IdleSeconds);
        long up = 0;
        long down = 0;
        var limited = false;

        async Task Copy(Stream from, Stream to, bool toUpstream)
        {
            var buffer = new byte[16 * 1024];

            while (true)
            {
                var read = await from.ReadAsync(buffer, idle.Token);

                if (read == 0)
                {
                    return;
                }

                idle.CancelAfter(idleFor);
                usage.AddBytes(sandboxId, read);

                if (toUpstream)
                {
                    Interlocked.Add(ref up, read);
                }
                else
                {
                    Interlocked.Add(ref down, read);
                }

                if (usage.BytesInLastHour(sandboxId) >= limit)
                {
                    limited = true;
                    await idle.CancelAsync();
                    return;
                }

                await to.WriteAsync(buffer.AsMemory(0, read), idle.Token);
            }
        }

        var fromClient = Copy(client, upstream, toUpstream: true).ContinueWith(
            finished =>
            {
                if (finished.IsCompletedSuccessfully)
                {
                    HalfClose(upstream);
                }
            },
            CancellationToken.None,
            TaskContinuationOptions.None,
            TaskScheduler.Default);
        var fromUpstream = Copy(upstream, client, toUpstream: false);

        var outcome = "ok";

        try
        {
            await fromUpstream;
            HalfClose(client);
        }
#pragma warning disable DRV0005
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            outcome = "idle";
        }
#pragma warning restore DRV0005
        finally
        {
            await idle.CancelAsync();
            await Task.WhenAny(fromClient, Task.Delay(TimeSpan.FromSeconds(1), time, CancellationToken.None));
        }

        return (Interlocked.Read(ref up), Interlocked.Read(ref down), Volatile.Read(ref limited) ? "limit" : outcome);
    }

    private static void HalfClose(Stream stream)
    {
        if (stream is NetworkStream { Socket: { Connected: true } socket })
        {
            try
            {
                socket.Shutdown(SocketShutdown.Send);
            }
#pragma warning disable DRV0005
            catch (SocketException)
            {
                // The other side is already gone.
            }
#pragma warning restore DRV0005
        }
    }

    #endregion

    #region Reading And Refusing

    private async Task<(ProxyRequestHead? Head, byte[] Leftover)> ReadHead(Stream client, CancellationToken cancellationToken)
    {
        var buffer = new byte[ProxyRequestHead.MaxBytes + 4096];
        var length = 0;

        while (length < ProxyRequestHead.MaxBytes + headEnd.Length)
        {
            var read = await client.ReadAsync(buffer.AsMemory(length, Math.Min(4096, buffer.Length - length)), cancellationToken);

            if (read == 0)
            {
                return (null, []);
            }

            var searchFrom = Math.Max(0, length - headEnd.Length + 1);
            length += read;
            var end = buffer.AsSpan(searchFrom, length - searchFrom).IndexOf(headEnd);

            if (end >= 0)
            {
                var headLength = searchFrom + end;
                var head = headLength <= ProxyRequestHead.MaxBytes
                    ? ProxyRequestHead.Parse(Encoding.ASCII.GetString(buffer, 0, headLength))
                    : null;

                return (head, buffer[(headLength + headEnd.Length)..length]);
            }
        }

        return (null, []);
    }

    private static async Task Refuse(Stream client, int status, string sentence, string? extraHeader, CancellationToken cancellationToken)
    {
        var reason = status switch
        {
            400 => "Bad Request",
            403 => "Forbidden",
            407 => "Proxy Authentication Required",
            429 => "Too Many Requests",
            _ => "Bad Gateway",
        };
        var body = Encoding.UTF8.GetBytes($"{sentence}\n");
        var head = $"HTTP/1.1 {status} {reason}\r\n{(extraHeader is null ? string.Empty : $"{extraHeader}\r\n")}Content-Type: text/plain; charset=utf-8\r\nContent-Length: {body.Length}\r\nConnection: close\r\n\r\n";

        try
        {
            await client.WriteAsync(Encoding.ASCII.GetBytes(head), cancellationToken);
            await client.WriteAsync(body, cancellationToken);
            await client.FlushAsync(cancellationToken);
        }
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is IOException or SocketException or ObjectDisposedException)
        {
            // The sandbox left before it read the refusal. The log line still says what was decided.
        }
#pragma warning restore DRV0005
    }

    #endregion

    #region Sign-In Failures

    private bool Blocked(string peer)
    {
        var minute = time.GetUtcNow().ToUnixTimeSeconds() / 60;

        return failures.TryGetValue(peer, out var known) && known.Minute == minute && known.Count >= settings.Value.SignInFailuresPerMinute;
    }

    private void Failed(string peer)
    {
        var minute = time.GetUtcNow().ToUnixTimeSeconds() / 60;

        if (failures.Count > 4096)
        {
            failures.Clear();
        }

        failures.AddOrUpdate(
            peer,
            _ => (minute, 1),
            (_, known) => known.Minute == minute ? (minute, known.Count + 1) : (minute, 1));
    }

    #endregion
}
