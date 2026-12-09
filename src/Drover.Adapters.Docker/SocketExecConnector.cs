namespace Drover.Adapters.Docker;

/// <summary>
/// Opens a socket to the engine, or to the proxy in front of it, sends one upgrade request by hand and reads its
/// headers, then returns the socket as a stream. Only the headers are parsed; everything after is the exec's stream.
/// </summary>
internal sealed class SocketExecConnector(DockerEndpoint endpoint) : IExecConnector
{
    #region Constants

    private const int MaxHeaderBytes = 16 * 1024;

    private const int MaxErrorBytes = 8 * 1024;

    #endregion

    #region Interface Implementations

    public async Task<ExecConnection> Open(string path, ReadOnlyMemory<byte> body, CancellationToken cancellationToken)
    {
        var socket = await Connect(cancellationToken);
        var stream = new NetworkStream(socket, ownsSocket: true);

        try
        {
            var head = Encoding.ASCII.GetBytes(string.Join(
                "\r\n",
                [
                    $"POST {path} HTTP/1.1",
                    "Host: docker",
                    "Content-Type: application/json",
                    $"Content-Length: {body.Length}",
                    "Connection: Upgrade",
                    "Upgrade: tcp",
                    "",
                    "",
                ]));
            await stream.WriteAsync(head, cancellationToken);
            await stream.WriteAsync(body, cancellationToken);

            var (status, headers) = await ReadHead(stream, cancellationToken);

            if (status is not (101 or 200))
            {
                throw DockerFailures.FromStatus(status, await ReadMessage(stream, headers, cancellationToken));
            }

            return new ExecConnection(stream, () =>
            {
                socket.Shutdown(SocketShutdown.Send);
                return ValueTask.CompletedTask;
            });
        }
        catch
        {
            await stream.DisposeAsync();
            throw;
        }
    }

    #endregion

    #region Private Methods

    private async Task<Socket> Connect(CancellationToken cancellationToken)
    {
        var socket = endpoint.SocketPath is null
            ? new Socket(SocketType.Stream, ProtocolType.Tcp)
            : new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);

        try
        {
            await socket.ConnectAsync(
                endpoint.SocketPath is { } socketPath ? new UnixDomainSocketEndPoint(socketPath) : new System.Net.DnsEndPoint(endpoint.Host, endpoint.Port),
                cancellationToken);

            return socket;
        }
        catch (SocketException)
        {
            socket.Dispose();
            throw DockerFailures.Unreachable();
        }
    }

    /// <summary>Reads byte by byte up to the blank line, so no byte of the exec's stream is read ahead and lost.</summary>
    private static async Task<(int Status, string Headers)> ReadHead(Stream stream, CancellationToken cancellationToken)
    {
        var text = new StringBuilder();
        var one = new byte[1];

        while (!text.ToString().EndsWith("\r\n\r\n", StringComparison.Ordinal))
        {
            if (text.Length > MaxHeaderBytes || await stream.ReadAsync(one, cancellationToken) == 0)
            {
                throw DockerFailures.Malformed();
            }

            text.Append((char)one[0]);
        }

        var head = text.ToString();
        var parts = head.Split(' ', 3);

        return parts.Length >= 2 && int.TryParse(parts[1], CultureInfo.InvariantCulture, out var status)
            ? (status, head)
            : throw DockerFailures.Malformed();
    }

    /// <summary>The engine's error message, when its answer says how long the body is. Never repeated to anyone.</summary>
    private static async Task<string?> ReadMessage(Stream stream, string headers, CancellationToken cancellationToken)
    {
        var line = headers.Split("\r\n").FirstOrDefault(
            header => header.StartsWith("Content-Length:", StringComparison.OrdinalIgnoreCase));

        if (line is null || !int.TryParse(line["Content-Length:".Length..].Trim(), CultureInfo.InvariantCulture, out var length)
            || length is <= 0 or > MaxErrorBytes)
        {
            return null;
        }

        var bytes = new byte[length];
        await stream.ReadExactlyAsync(bytes, cancellationToken);

        try
        {
            return JsonSerializer.Deserialize<EngineMessage>(bytes, JsonSerializerOptions.Web)?.Message;
        }
#pragma warning disable DRV0005
        catch (JsonException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    #endregion
}
