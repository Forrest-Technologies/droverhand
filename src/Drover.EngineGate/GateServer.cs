namespace Drover.EngineGate;

/// <summary>
/// One connection from the Drover server, to its end. The gate reads each request head, reads and checks the body of
/// the calls that make a container, an exec, a network or a volume, and sends the request on to the socket proxy over
/// a connection of its own, one request per connection. A request it cannot read exactly, or does not allow, gets 403
/// with one fixed sentence, and the reason (a field name, never a value) goes to the log. Only an exec start is
/// relayed as a stream, and only after the engine answers 101 to it: any other answer ends the connection, so a second
/// request cannot ride behind a first the gate has already passed.
/// </summary>
internal sealed partial class GateServer(
    GateSettings settings,
    Func<CancellationToken, ValueTask<Stream>> openUpstream,
    ILogger<GateServer> logger)
{
    #region Constants

    public const string RefusalSentence = "The docker gate refused this request. It only allows the calls the sandbox adapter makes, with the settings it uses.";

    private const int MaxExecStartBody = 4096;

    private static readonly TimeSpan readLimit = TimeSpan.FromSeconds(30);

    private static readonly TimeSpan idleLimit = TimeSpan.FromMinutes(5);

    #endregion

    #region Public Methods

    /// <summary>Serves one connection. Never throws except for cancellation: a failure closes the connection and is logged by kind.</summary>
    public async Task Serve(Stream client, string peer, CancellationToken cancellationToken)
    {
        var route = "unread";

        try
        {
            using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            limit.CancelAfter(readLimit);

            if (await ReadHead(client, limit.Token) is not var (headBytes, leftover) || GateHead.Parse(headBytes) is not { } head)
            {
                await Refuse(client, cancellationToken);
                logger.LogWarning("Gate refused {Route} {Reason} from {Peer}", route, "head", peer);

                return;
            }

            var (kind, name) = Classify(head);
            route = kind.ToString();

            if (head.HasTransferEncoding || head.ContentLength > GateSettings.MaxBodyBytes || (kind != Route.ExecStart && head.Header("Upgrade") is not null))
            {
                await Refuse(client, cancellationToken);
                logger.LogWarning("Gate refused {Route} {Reason} from {Peer}", route, "framing", peer);

                return;
            }

            var (body, extra) = await ReadBody(client, leftover, head.ContentLength, limit.Token);

            if (Check(kind, head, name, body) is { } reason)
            {
                await Refuse(client, cancellationToken);
                logger.LogWarning("Gate refused {Route} {Reason} from {Peer}", route, reason, peer);

                return;
            }

            await using var upstream = await openUpstream(cancellationToken);
            var upgrade = kind == Route.ExecStart;
            await upstream.WriteAsync(head.Forwarded(upgrade), cancellationToken);
            await upstream.WriteAsync(body, cancellationToken);

            if (upgrade)
            {
                await RelayUpgrade(client, upstream, extra, cancellationToken);
            }
            else
            {
                await Copy(upstream, client, cancellationToken);
            }
        }
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is IOException or SocketException or ObjectDisposedException or OperationCanceledException && !cancellationToken.IsCancellationRequested)
        {
            logger.LogInformation("Gate connection from {Peer} ended on {Route}: {Failure}", peer, route, failure.GetType().Name);
        }
#pragma warning restore DRV0005
    }

    /// <summary>
    /// Ends a connection the way that lets the client read the answer: stop sending, then read and drop what the client
    /// still sends for a moment. Closing at once with unread bytes would reset the connection and could cut the answer short.
    /// </summary>
    public static async Task Finish(Socket socket, CancellationToken cancellationToken)
    {
        try
        {
            socket.Shutdown(SocketShutdown.Send);
        }
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is SocketException or ObjectDisposedException)
        {
            return;
        }
#pragma warning restore DRV0005

        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        limit.CancelAfter(TimeSpan.FromSeconds(2));
        var buffer = new byte[4096];

        try
        {
            while (await socket.ReceiveAsync(buffer, limit.Token) > 0)
            {
                // Dropped: nothing after a request the gate has answered is read.
            }
        }
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is SocketException or OperationCanceledException or ObjectDisposedException)
        {
            // The client is gone or took too long. Either way the connection is closed next.
        }
#pragma warning restore DRV0005
    }

    #endregion

    #region Rules

    private enum Route
    {
        Forward,
        ContainerCreate,
        ExecCreate,
        ExecStart,
        VolumeCreate,
        NetworkCreate,
        NetworkConnect,
        NetworkDisconnect,
    }

    private (Route Kind, string Name) Classify(GateHead head)
    {
        if (!head.Method.Equals("POST", StringComparison.Ordinal))
        {
            return (Route.Forward, string.Empty);
        }

        var path = Version().Replace(head.Path, string.Empty);

        if (path == "/containers/create")
        {
            var name = Name().Match(head.Query);

            return (Route.ContainerCreate, name.Success ? name.Groups[1].Value : string.Empty);
        }

        if (ContainerExec().IsMatch(path))
        {
            return (Route.ExecCreate, string.Empty);
        }

        return path switch
        {
            "/volumes/create" => (Route.VolumeCreate, string.Empty),
            "/networks/create" => (Route.NetworkCreate, string.Empty),
            _ when ExecStart().IsMatch(path) => (Route.ExecStart, string.Empty),
            _ when NetworkAction().Match(path) is { Success: true } action =>
                (action.Groups[1].Value == "connect" ? Route.NetworkConnect : Route.NetworkDisconnect, string.Empty),
            _ => (Route.Forward, string.Empty),
        };
    }

    /// <summary>Null when the request may go on, otherwise the code for the log.</summary>
    private string? Check(Route kind, GateHead head, string name, byte[] body) =>
        kind switch
        {
            Route.ContainerCreate => head.Query != $"name={name}" || !BodyRules.IsContainerName(name) ? "name" : BodyRules.ContainerCreate(body, name, settings),
            Route.ExecCreate => head.Query.Length > 0 ? "query" : BodyRules.ExecCreate(body, settings),
            Route.VolumeCreate => head.Query.Length > 0 ? "query" : BodyRules.VolumeCreate(body),
            Route.NetworkCreate => head.Query.Length > 0 ? "query" : BodyRules.NetworkCreate(body),
            Route.NetworkConnect => head.Query.Length > 0 ? "query" : BodyRules.NetworkConnect(body, settings),
            Route.NetworkDisconnect => head.Query.Length > 0 ? "query" : BodyRules.NetworkDisconnect(body),
            Route.ExecStart => ExecStartAllowed(head),
            _ => null,
        };

    private static string? ExecStartAllowed(GateHead head) =>
        string.Equals(head.Header("Upgrade"), "tcp", StringComparison.OrdinalIgnoreCase)
        && head.Header("Connection")?.Contains("upgrade", StringComparison.OrdinalIgnoreCase) == true
        && head.ContentLength <= MaxExecStartBody
        && head.Query.Length == 0
            ? null
            : "exec_start";

    #endregion

    #region Reading And Relaying

    private static async Task<(byte[] Head, byte[] Leftover)?> ReadHead(Stream stream, CancellationToken cancellationToken)
    {
        var seen = new List<byte>();
        var buffer = new byte[2048];

        while (seen.Count < GateHead.MaxBytes + buffer.Length)
        {
            var read = await stream.ReadAsync(buffer, cancellationToken);

            if (read == 0)
            {
                return null;
            }

            seen.AddRange(buffer.AsSpan(0, read).ToArray());
            var all = seen.ToArray();
            var end = all.AsSpan().IndexOf("\r\n\r\n"u8);

            if (end >= 0)
            {
                return end + 4 <= GateHead.MaxBytes ? (all[..(end + 4)], all[(end + 4)..]) : null;
            }
        }

        return null;
    }

    /// <summary>The body's bytes, and what came after them on the connection, which is only kept for a stream that follows.</summary>
    private static async Task<(byte[] Body, byte[] Extra)> ReadBody(Stream stream, byte[] leftover, long length, CancellationToken cancellationToken)
    {
        var body = new byte[length];
        var have = (int)Math.Min(length, leftover.Length);
        leftover.AsSpan(0, have).CopyTo(body);

        if (have < length)
        {
            await stream.ReadExactlyAsync(body.AsMemory(have), cancellationToken);
        }

        return (body, leftover[have..]);
    }

    private static async Task Copy(Stream from, Stream to, CancellationToken cancellationToken)
    {
        var buffer = new byte[16 * 1024];

        while (true)
        {
            using var idle = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            idle.CancelAfter(idleLimit);
            var read = await from.ReadAsync(buffer, idle.Token);

            if (read == 0)
            {
                return;
            }

            await to.WriteAsync(buffer.AsMemory(0, read), cancellationToken);
        }
    }

    /// <summary>
    /// Sends on the engine's answer to an exec start. A 101 turns the connection into a byte stream both ways, with
    /// half close kept. Any other answer is passed on and the connection ends.
    /// </summary>
    private static async Task RelayUpgrade(Stream client, Stream upstream, byte[] extra, CancellationToken cancellationToken)
    {
        if (await ReadHead(upstream, cancellationToken) is not var (answer, afterHead))
        {
            return;
        }

        await client.WriteAsync(answer, cancellationToken);

        if (!Encoding.Latin1.GetString(answer).StartsWith("HTTP/1.1 101", StringComparison.Ordinal))
        {
            await client.WriteAsync(afterHead, cancellationToken);
            await Copy(upstream, client, cancellationToken);

            return;
        }

        await client.WriteAsync(afterHead, cancellationToken);
        await upstream.WriteAsync(extra, cancellationToken);

        async Task Pipe(Stream from, Stream to)
        {
            var buffer = new byte[16 * 1024];

            while (true)
            {
                var read = await from.ReadAsync(buffer, cancellationToken);

                if (read == 0)
                {
                    HalfClose(to);

                    return;
                }

                await to.WriteAsync(buffer.AsMemory(0, read), cancellationToken);
            }
        }

        await Task.WhenAll(Pipe(client, upstream), Pipe(upstream, client));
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

    private static async Task Refuse(Stream client, CancellationToken cancellationToken)
    {
        var body = Encoding.UTF8.GetBytes(RefusalSentence);
        var head = $"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: {body.Length}\r\nConnection: close\r\n\r\n";

        await client.WriteAsync(Encoding.ASCII.GetBytes(head), cancellationToken);
        await client.WriteAsync(body, cancellationToken);
        await client.FlushAsync(cancellationToken);
    }

    #endregion

    #region Patterns

    [GeneratedRegex(@"^/v[0-9]+\.[0-9]+(?=/)", RegexOptions.CultureInvariant)]
    private static partial Regex Version();

    [GeneratedRegex(@"^name=(drover-[0-9a-f]{32})$", RegexOptions.CultureInvariant)]
    private static partial Regex Name();

    [GeneratedRegex(@"^/containers/drover-[0-9a-f]{32}/exec$", RegexOptions.CultureInvariant)]
    private static partial Regex ContainerExec();

    [GeneratedRegex(@"^/exec/[0-9a-f]{64}/start$", RegexOptions.CultureInvariant)]
    private static partial Regex ExecStart();

    [GeneratedRegex(@"^/networks/drover-net-[0-9a-f]{32}/(connect|disconnect)$", RegexOptions.CultureInvariant)]
    private static partial Regex NetworkAction();

    #endregion
}
