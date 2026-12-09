namespace Drover.Adapters.Tests;

/// <summary>The gate's handling of a connection over real loopback sockets: what it forwards, what it refuses, and the exec stream.</summary>
public sealed class EngineGateServerTests
{
    #region Private Fields

    private static readonly CancellationToken cancel = TestContext.Current.CancellationToken;

    private static readonly GateSettings settings = new() { Images = [DockerRig.Image] };

    private static readonly string execId = new('a', 64);

    #endregion

    #region Forwarding

    [Fact]
    public async Task An_allowed_container_request_goes_on_with_its_body_unchanged_and_the_answer_comes_back()
    {
        var rig = new Rig();
        var body = Create();
        var request = Post($"/containers/create?name={DockerRig.ContainerName}", body);

        var client = await rig.Start(request);
        var upstream = await rig.NextUpstream();
        var seen = await upstream.ReadRequest();

        seen.Head.Should().StartWith($"POST /containers/create?name={DockerRig.ContainerName} HTTP/1.1\r\n").And.Contain("Connection: close");
        seen.Body.Should().Equal(body);

        await upstream.Write(Encoding.ASCII.GetBytes("HTTP/1.1 201 Created\r\nContent-Length: 2\r\n\r\n{}"));
        upstream.Shutdown();

        (await client.ReadToEnd()).Should().EndWith("\r\n\r\n{}").And.StartWith("HTTP/1.1 201");
        await rig.Done;
    }

    [Fact]
    public async Task A_version_prefix_does_not_get_a_request_past_the_checks()
    {
        var rig = new Rig();
        var request = Post($"/v1.45/containers/create?name={DockerRig.ContainerName}", Mutated(Create(), body => body["HostConfig"]!["Privileged"] = true));

        var client = await rig.Start(request);

        (await client.ReadToEnd()).Should().StartWith("HTTP/1.1 403");
        rig.Opened.Should().Be(0);
    }

    [Fact]
    public async Task A_request_the_gate_has_no_rule_for_is_sent_on_for_the_socket_proxy_to_judge()
    {
        var rig = new Rig();

        var client = await rig.Start("GET /v1.45/_ping HTTP/1.1\r\nHost: docker-gate\r\nConnection: keep-alive\r\n\r\n");
        var upstream = await rig.NextUpstream();
        var seen = await upstream.ReadRequest();

        seen.Head.Should().StartWith("GET /v1.45/_ping HTTP/1.1\r\n").And.Contain("Connection: close").And.NotContain("keep-alive");
        await upstream.Write(Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK"));
        upstream.Shutdown();
        (await client.ReadToEnd()).Should().EndWith("OK");
    }

    [Fact]
    public async Task A_second_request_behind_the_first_is_never_sent_on()
    {
        var rig = new Rig();
        var evil = Post($"/containers/create?name={DockerRig.ContainerName}", Mutated(Create(), body => body["HostConfig"]!["Privileged"] = true));

        var client = await rig.Start($"GET /_ping HTTP/1.1\r\nHost: x\r\n\r\n{evil}");
        var upstream = await rig.NextUpstream();
        var seen = await upstream.ReadRequest();
        await upstream.Write(Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"));
        upstream.Shutdown();
        _ = await client.ReadToEnd();

        seen.Head.Should().NotContain("containers/create");
        seen.Body.Should().BeEmpty();
        (await upstream.RestOfInput()).Should().BeEmpty("nothing after the first request reaches the engine side");
        rig.Opened.Should().Be(1);
    }

    #endregion

    #region Refusals

    [Fact]
    public async Task A_refused_request_gets_403_with_one_fixed_sentence_and_nothing_goes_on()
    {
        var rig = new Rig();
        var request = Post($"/containers/create?name={DockerRig.ContainerName}", Mutated(Create(), body => body["HostConfig"]!["Binds"] = new JsonArray("/:/host")));

        var client = await rig.Start(request);

        var answer = await client.ReadToEnd();
        answer.Should().StartWith("HTTP/1.1 403").And.EndWith(GateServer.RefusalSentence);
        answer.Should().NotContain("Binds", "the answer does not say which field, or echo any value");
        rig.Opened.Should().Be(0);
        rig.Logs.Should().Contain(line => line.Contains("Binds", StringComparison.Ordinal), "the log does say which field");
    }

    [Theory]
    [InlineData("chunked")]
    [InlineData("two lengths")]
    [InlineData("length and encoding")]
    [InlineData("negative length")]
    [InlineData("huge length")]
    [InlineData("folded header")]
    [InlineData("space before colon")]
    [InlineData("bare line feed")]
    [InlineData("nul")]
    [InlineData("http 2 line")]
    [InlineData("absolute target")]
    [InlineData("upgrade on create")]
    public async Task A_request_that_could_be_read_two_ways_is_refused(string why)
    {
        var rig = new Rig();
        var path = $"/containers/create?name={DockerRig.ContainerName}";
        var body = Encoding.UTF8.GetString(Create());
        var request = why switch
        {
            "chunked" => $"POST {path} HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n{body.Length:x}\r\n{body}\r\n0\r\n\r\n",
            "two lengths" => $"POST {path} HTTP/1.1\r\nContent-Length: {body.Length}\r\nContent-Length: 2\r\n\r\n{body}",
            "length and encoding" => $"POST {path} HTTP/1.1\r\nContent-Length: {body.Length}\r\nTransfer-Encoding: chunked\r\n\r\n{body}",
            "negative length" => $"POST {path} HTTP/1.1\r\nContent-Length: -1\r\n\r\n{body}",
            "huge length" => $"POST {path} HTTP/1.1\r\nContent-Length: 99999999\r\n\r\n{body}",
            "folded header" => $"POST {path} HTTP/1.1\r\nX-A: b\r\n c\r\nContent-Length: {body.Length}\r\n\r\n{body}",
            "space before colon" => $"POST {path} HTTP/1.1\r\nContent-Length : {body.Length}\r\n\r\n{body}",
            "bare line feed" => $"POST {path} HTTP/1.1\nContent-Length: {body.Length}\r\n\r\n{body}",
            "nul" => $"POST {path} HTTP/1.1\r\nX-A: b\0c\r\nContent-Length: {body.Length}\r\n\r\n{body}",
            "http 2 line" => $"POST {path} HTTP/2\r\nContent-Length: {body.Length}\r\n\r\n{body}",
            "absolute target" => $"POST http://docker-proxy{path} HTTP/1.1\r\nContent-Length: {body.Length}\r\n\r\n{body}",
            _ => $"POST {path} HTTP/1.1\r\nConnection: Upgrade\r\nUpgrade: tcp\r\nContent-Length: {body.Length}\r\n\r\n{body}",
        };

        var client = await rig.Start(request);

        (await client.ReadToEnd()).Should().StartWith("HTTP/1.1 403", why);
        rig.Opened.Should().Be(0, why);
    }

    [Theory]
    [InlineData("/containers/create")]
    [InlineData("/containers/create?name=web")]
    [InlineData("/containers/create?name=drover-00000000000000000000000000000001&platform=x")]
    [InlineData("/containers/create?name=drover-00000000000000000000000000000001&name=drover-00000000000000000000000000000002")]
    public async Task A_container_is_only_made_under_a_name_in_the_adapters_shape(string target)
    {
        var rig = new Rig();

        var client = await rig.Start(Post(target, Create()));

        (await client.ReadToEnd()).Should().StartWith("HTTP/1.1 403");
        rig.Opened.Should().Be(0);
    }

    [Fact]
    public async Task An_exec_with_a_query_or_a_privileged_exec_is_refused()
    {
        var rig = new Rig();
        var exec = EngineClient.Serialize(new ExecCreateRequest(true, true, true, false, null, [], ["ls"]));

        (await (await rig.Start(Post($"/containers/{DockerRig.ContainerName}/exec?x=1", exec))).ReadToEnd()).Should().StartWith("HTTP/1.1 403");
        (await (await rig.Start(Post($"/containers/{DockerRig.ContainerName}/exec", Mutated(exec, body => body["Privileged"] = true)))).ReadToEnd()).Should().StartWith("HTTP/1.1 403");
        rig.Opened.Should().Be(0);
    }

    [Fact]
    public async Task A_good_exec_goes_on()
    {
        var rig = new Rig();
        var exec = EngineClient.Serialize(new ExecCreateRequest(true, true, true, false, null, [], ["ls"]));

        _ = await rig.Start(Post($"/containers/{DockerRig.ContainerName}/exec", exec));
        var upstream = await rig.NextUpstream();

        (await upstream.ReadRequest()).Body.Should().Equal(exec);
    }

    #endregion

    #region Exec streams

    [Fact]
    public async Task An_exec_start_becomes_a_byte_stream_after_a_101_with_half_close_kept()
    {
        var rig = new Rig();
        var client = await rig.Start(ExecStart());
        var upstream = await rig.NextUpstream();
        var seen = await upstream.ReadRequest();

        seen.Head.Should().Contain("Upgrade: tcp").And.Contain("Connection: Upgrade");
        await upstream.Write(Encoding.ASCII.GetBytes("HTTP/1.1 101 UPGRADED\r\nContent-Type: application/vnd.docker.raw-stream\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n"));
        (await client.ReadHead()).Should().StartWith("HTTP/1.1 101");

        var payload = new byte[100_000];
        RandomNumberGenerator.Fill(payload);
        await client.Write(payload);
        client.Shutdown();
        var received = new byte[payload.Length];
        await upstream.ReadExactly(received);
        received.Should().Equal(payload);
        (await upstream.RestOfInput()).Should().BeEmpty("the client's half close reaches the engine side");

        var output = new byte[50_000];
        RandomNumberGenerator.Fill(output);
        await upstream.Write(output);
        upstream.Shutdown();
        var back = new MemoryStream();
        await client.Stream.CopyToAsync(back, cancel);
        back.ToArray().Should().Equal(output);
        await rig.Done;
    }

    [Fact]
    public async Task An_exec_start_the_engine_answers_with_anything_but_101_ends_there_and_nothing_more_is_sent_on()
    {
        var rig = new Rig();
        var evil = Post($"/containers/create?name={DockerRig.ContainerName}", Mutated(Create(), body => body["HostConfig"]!["Privileged"] = true));
        var client = await rig.Start(ExecStart());
        var upstream = await rig.NextUpstream();
        _ = await upstream.ReadRequest();

        await client.Write(Encoding.ASCII.GetBytes(evil));
        await upstream.Write(Encoding.ASCII.GetBytes("HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"));
        upstream.Shutdown();

        (await client.ReadToEnd()).Should().StartWith("HTTP/1.1 404");
        (await upstream.RestOfInput()).Should().BeEmpty();
    }

    [Theory]
    [InlineData("no upgrade")]
    [InlineData("wrong upgrade")]
    [InlineData("big body")]
    public async Task An_exec_start_that_is_not_a_plain_upgrade_is_refused(string why)
    {
        var rig = new Rig();
        var request = why switch
        {
            "no upgrade" => $"POST /exec/{execId}/start HTTP/1.1\r\nContent-Length: 2\r\n\r\n{{}}",
            "wrong upgrade" => $"POST /exec/{execId}/start HTTP/1.1\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nContent-Length: 2\r\n\r\n{{}}",
            _ => $"POST /exec/{execId}/start HTTP/1.1\r\nConnection: Upgrade\r\nUpgrade: tcp\r\nContent-Length: 9000\r\n\r\n{new string('x', 9000)}",
        };

        (await (await rig.Start(request)).ReadToEnd()).Should().StartWith("HTTP/1.1 403", why);
        rig.Opened.Should().Be(0);
    }

    #endregion

    #region Private Methods

    private static byte[] Create() =>
        EngineClient.Serialize(ContainerProfile.Build(DockerRig.Spec(), new DockerOptions { Endpoint = DockerRig.Endpoint, Image = DockerRig.Image }, DockerRig.ContainerName, "hash"));

    private static byte[] Mutated(byte[] body, Action<JsonObject> change)
    {
        var node = JsonNode.Parse(body)!.AsObject();
        change(node);

        return Encoding.UTF8.GetBytes(node.ToJsonString());
    }

    private static string Post(string target, byte[] body) =>
        $"POST {target} HTTP/1.1\r\nHost: docker-gate\r\nContent-Type: application/json\r\nContent-Length: {body.Length}\r\n\r\n{Encoding.UTF8.GetString(body)}";

    private static string ExecStart() =>
        $"POST /exec/{execId}/start HTTP/1.1\r\nHost: docker-gate\r\nContent-Type: application/json\r\nConnection: Upgrade\r\nUpgrade: tcp\r\nContent-Length: 28\r\n\r\n{{\"Detach\":false,\"Tty\":false}}";

    #endregion

    #region Rig

    private sealed class Rig
    {
        #region Private Fields

        private readonly ConcurrentQueue<Ends> upstreams = new();

        private readonly ConcurrentQueue<string> logs = new();

        private int opened;

        #endregion

        #region Properties

        public int Opened => Volatile.Read(ref opened);

        public Task Done { get; private set; } = Task.CompletedTask;

        public IReadOnlyList<string> Logs => [.. logs];

        #endregion

        #region Public Methods

        public async Task<Ends> Start(string request)
        {
            var server = new GateServer(
                settings,
                async cancellation =>
                {
                    cancellation.ThrowIfCancellationRequested();
                    _ = Interlocked.Increment(ref opened);
                    var (near, far) = await Ends.Pair();
                    upstreams.Enqueue(far);

                    return near.OwnedStream();
                },
                new Capture(logs));
            var (client, proxySide) = await Ends.Pair();
            Done = Serve(server, proxySide);
            await client.Write(Encoding.Latin1.GetBytes(request));

            return client;
        }

        /// <summary>What the listener does: serve, then close the connection, which is what ends a client's read.</summary>
        private static async Task Serve(GateServer server, Ends connection)
        {
            await server.Serve(connection.Stream, "172.30.0.2", cancel);
            await GateServer.Finish(connection.Socket, cancel);
            connection.Socket.Dispose();
        }

        public async Task<Ends> NextUpstream()
        {
            for (var wait = 0; wait < 200; wait++)
            {
                if (upstreams.TryDequeue(out var upstream))
                {
                    return upstream;
                }

                await Task.Delay(25, cancel);
            }

            throw new InvalidOperationException("The gate never opened the engine side.");
        }

        #endregion
    }

    private sealed record Seen(string Head, byte[] Body);

    private sealed class Ends
    {
        #region Constructors

        private Ends(Socket socket) => Socket = socket;

        #endregion

        #region Properties

        public Socket Socket { get; }

        public NetworkStream Stream { get; private init; } = null!;

        #endregion

        #region Public Methods

        public static async Task<(Ends, Ends)> Pair()
        {
            using var listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            var connecting = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp);
            await connecting.ConnectAsync(new IPEndPoint(IPAddress.Loopback, ((IPEndPoint)listener.LocalEndpoint).Port), cancel);
            var accepted = await listener.AcceptSocketAsync(cancel);

            return (new Ends(connecting) { Stream = new NetworkStream(connecting, ownsSocket: false) }, new Ends(accepted) { Stream = new NetworkStream(accepted, ownsSocket: false) });
        }

        /// <summary>A stream that closes the socket when the gate disposes it, as the real connection to the proxy does.</summary>
        public NetworkStream OwnedStream() => new(Socket, ownsSocket: true);

        public async Task Write(byte[] bytes) => await Stream.WriteAsync(bytes, cancel);

        public async Task ReadExactly(byte[] buffer) => await Stream.ReadExactlyAsync(buffer, cancel);

        public void Shutdown() => Socket.Shutdown(SocketShutdown.Send);

        public async Task<string> ReadHead()
        {
            var seen = new StringBuilder();
            var one = new byte[1];

            while (!seen.ToString().EndsWith("\r\n\r\n", StringComparison.Ordinal) && await Stream.ReadAsync(one, cancel) > 0)
            {
                seen.Append((char)one[0]);
            }

            return seen.ToString();
        }

        public async Task<string> ReadToEnd()
        {
            var all = new MemoryStream();
            await Stream.CopyToAsync(all, cancel);

            return Encoding.Latin1.GetString(all.ToArray());
        }

        public async Task<Seen> ReadRequest()
        {
            var head = await ReadHead();
            var length = Regex.Match(head, @"Content-Length: (\d+)", RegexOptions.IgnoreCase) is { Success: true } match ? int.Parse(match.Groups[1].Value, System.Globalization.CultureInfo.InvariantCulture) : 0;
            var body = new byte[length];
            await Stream.ReadExactlyAsync(body, cancel);

            return new Seen(head, body);
        }

        /// <summary>What else arrives until the other end finishes sending, which for a gate that sends nothing more is nothing.</summary>
        public async Task<byte[]> RestOfInput()
        {
            using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancel);
            limit.CancelAfter(TimeSpan.FromSeconds(3));
            var rest = new MemoryStream();

            try
            {
                await Stream.CopyToAsync(rest, limit.Token);
            }
#pragma warning disable DRV0005
            catch (OperationCanceledException)
            {
                // Nothing came and nothing closed: nothing was sent.
            }
#pragma warning restore DRV0005

            return rest.ToArray();
        }

        #endregion
    }

    private sealed class Capture(ConcurrentQueue<string> lines) : ILogger<GateServer>
    {
        #region Interface Implementations

        public IDisposable? BeginScope<TState>(TState state)
            where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter) =>
            lines.Enqueue(formatter(state, exception));

        #endregion
    }

    #endregion
}
