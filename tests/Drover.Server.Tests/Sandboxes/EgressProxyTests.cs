namespace Drover.Server.Tests.Sandboxes;

/// <summary>
/// The egress proxy's rules over real loopback sockets: who may use it, what each network setting allows, which
/// addresses it never reaches, that a tunnel is relayed byte for byte, and what it writes to the log.
/// </summary>
public sealed class EgressProxyTests
{
    #region Private Fields

    private const string Token = "token-that-must-not-be-logged";

    private const string Peer = "172.30.0.2";

    private static readonly Guid sandbox = Guid.Parse("0193a8f0-0000-7000-8000-0000000000aa");

    private static readonly CancellationToken cancel = TestContext.Current.CancellationToken;

    #endregion

    #region Sign-in

    [Fact]
    public async Task A_request_without_credentials_gets_407_and_nothing_is_forwarded()
    {
        var rig = new Rig();

        var answer = await rig.Ask("CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n");

        answer.Should().StartWith("HTTP/1.1 407").And.Contain("Proxy-Authenticate: Basic");
        rig.Connected.Should().BeEmpty();
    }

    [Fact]
    public async Task Requests_that_ask_before_signing_in_never_block_the_address()
    {
        var rig = new Rig();

        for (var attempt = 0; attempt < 10; attempt++)
        {
            (await rig.Ask("CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")).Should().StartWith("HTTP/1.1 407");
        }

        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 200", "a browser or .NET asks first on every new connection, and is not guessing a login");
    }

    [Fact]
    public async Task A_wrong_token_gets_407_and_repeated_failures_from_one_address_are_slowed()
    {
        var rig = new Rig { Grant = null };
        var failing = Rig.Connect("example.com:443", "wrong");

        for (var attempt = 0; attempt < 3; attempt++)
        {
            (await rig.Ask(failing)).Should().StartWith("HTTP/1.1 407");
        }

        (await rig.Ask(failing)).Should().StartWith("HTTP/1.1 429");
        rig.Grant = Rig.Open;
        (await rig.Ask(Rig.Connect("example.com:443"), "172.30.0.9")).Should().StartWith("HTTP/1.1 200", "another address is not blocked");
        rig.Logs.Should().OnlyContain(line => !line.Contains("wrong", StringComparison.Ordinal) && !line.Contains(Token, StringComparison.Ordinal));
    }

    [Fact]
    public async Task An_origin_form_request_is_refused_so_the_server_is_never_proxied_to_itself()
    {
        var rig = new Rig();

        var answer = await rig.Ask($"GET /api/status HTTP/1.1\r\nHost: drover-egress:8081\r\nProxy-Authorization: {Rig.Basic()}\r\n\r\n");

        answer.Should().StartWith("HTTP/1.1 400");
        rig.Connected.Should().BeEmpty();
    }

    [Theory]
    [InlineData("GET ftp://example.com/file HTTP/1.1")]
    [InlineData("GET file:///etc/passwd HTTP/1.1")]
    [InlineData("GET gopher://example.com/ HTTP/1.1")]
    [InlineData("CONNECT /path HTTP/1.1")]
    [InlineData("CONNECT example.com HTTP/1.1")]
    public async Task Only_connect_and_http_urls_are_forwarded(string line)
    {
        var rig = new Rig();

        var answer = await rig.Ask($"{line}\r\nHost: example.com\r\nProxy-Authorization: {Rig.Basic()}\r\n\r\n");

        answer.Should().StartWith("HTTP/1.1 400");
        rig.Connected.Should().BeEmpty();
    }

    #endregion

    #region Network settings

    [Fact]
    public async Task A_closed_network_refuses_everything()
    {
        var rig = new Rig { Grant = Rig.Off };

        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 403");
        rig.Connected.Should().BeEmpty();
        rig.Logs.Should().Contain(line => line.Contains("Egress network_off", StringComparison.Ordinal));
    }

    [Fact]
    public async Task Named_hosts_reach_only_those_hosts_and_a_wildcard_means_names_below_it()
    {
        var rig = new Rig { Grant = Rig.Allowlist("api.example.com", "*.cdn.example.net") };

        (await rig.Ask(Rig.Connect("api.example.com:443"))).Should().StartWith("HTTP/1.1 200");
        (await rig.Ask(Rig.Connect("a.b.cdn.example.net:443"))).Should().StartWith("HTTP/1.1 200");
        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 403");
        (await rig.Ask(Rig.Connect("cdn.example.net:443"))).Should().StartWith("HTTP/1.1 403", "the wildcard is for names below it");
        (await rig.Ask(Rig.Connect("evilapi.example.com:443"))).Should().StartWith("HTTP/1.1 403");
        (await rig.Ask(Rig.Connect("api.example.com.evil.test:443"))).Should().StartWith("HTTP/1.1 403");
    }

    [Fact]
    public async Task Named_hosts_also_reach_the_trusted_hosts_and_nothing_else()
    {
        var rig = new Rig { Grant = Rig.Allowlist("api.example.com") };

        (await rig.Ask(Rig.Connect("api.nuget.org:443"))).Should().StartWith("HTTP/1.1 200");
        (await rig.Ask(Rig.Connect("objects.githubusercontent.com:443"))).Should().StartWith("HTTP/1.1 200");
        (await rig.Ask(Rig.Connect("api.anthropic.com:443"))).Should().StartWith("HTTP/1.1 200");
        (await rig.Ask(Rig.Connect("github.com.evil.test:443"))).Should().StartWith("HTTP/1.1 403", "a trusted name inside another is not trusted");
        (await rig.Ask(Rig.Connect("example.org:443"))).Should().StartWith("HTTP/1.1 403");
    }

    [Fact]
    public async Task An_open_network_reaches_any_public_host()
    {
        var rig = new Rig { Grant = Rig.Open };

        (await rig.Ask(Rig.Connect("anything.example.org:443"))).Should().StartWith("HTTP/1.1 200");
        rig.Connected.Should().ContainSingle();
    }

    [Fact]
    public async Task A_change_of_setting_applies_to_the_next_connection()
    {
        var rig = new Rig { Grant = Rig.Open };

        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 200");
        rig.Grant = Rig.Off;
        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 403");
        rig.Grant = null;
        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 407", "a destroyed sandbox has no grant");
    }

    [Theory]
    [InlineData(22)]
    [InlineData(25)]
    [InlineData(3306)]
    [InlineData(5432)]
    [InlineData(2375)]
    public async Task Only_web_ports_are_forwarded_even_on_an_open_network(int port)
    {
        var rig = new Rig { Grant = Rig.Open };

        (await rig.Ask(Rig.Connect($"example.com:{port}"))).Should().StartWith("HTTP/1.1 403");
        rig.Connected.Should().BeEmpty();
    }

    #endregion

    #region Private addresses

    [Theory]
    [InlineData("10.0.0.5")]
    [InlineData("172.16.4.4")]
    [InlineData("192.168.1.1")]
    [InlineData("127.0.0.1")]
    [InlineData("169.254.169.254")]
    [InlineData("100.64.0.1")]
    [InlineData("0.0.0.0")]
    [InlineData("198.18.0.1")]
    [InlineData("::1")]
    [InlineData("fd00::1")]
    [InlineData("fe80::1")]
    [InlineData("::ffff:10.0.0.1")]
    [InlineData("::ffff:169.254.169.254")]
    public async Task A_private_or_reserved_address_literal_is_never_reached(string address)
    {
        var rig = new Rig { Grant = Rig.Open };
        var host = address.Contains(':', StringComparison.Ordinal) ? $"[{address}]" : address;

        (await rig.Ask(Rig.Connect($"{host}:443"))).Should().StartWith("HTTP/1.1 403");
        rig.Connected.Should().BeEmpty();
        rig.Logs.Should().Contain(line => line.Contains("blocked_address", StringComparison.Ordinal));
    }

    [Theory]
    [InlineData("10.0.0.5")]
    [InlineData("169.254.169.254")]
    [InlineData("127.0.0.1")]
    [InlineData("fd00::1")]
    public async Task A_name_that_resolves_to_a_private_address_is_never_reached(string resolved)
    {
        var rig = new Rig { Grant = Rig.Open };
        rig.Resolves["rebind.example.com"] = [IPAddress.Parse(resolved)];

        (await rig.Ask(Rig.Connect("rebind.example.com:443"))).Should().StartWith("HTTP/1.1 403");
        rig.Connected.Should().BeEmpty();
    }

    [Fact]
    public async Task A_name_with_any_private_address_among_its_answers_is_refused()
    {
        var rig = new Rig { Grant = Rig.Open };
        rig.Resolves["mixed.example.com"] = [IPAddress.Parse("93.184.216.34"), IPAddress.Parse("10.0.0.5")];

        (await rig.Ask(Rig.Connect("mixed.example.com:443"))).Should().StartWith("HTTP/1.1 403");
        rig.Connected.Should().BeEmpty();
    }

    [Fact]
    public async Task The_connection_is_made_to_the_address_that_was_checked_and_the_name_is_looked_up_once()
    {
        var rig = new Rig { Grant = Rig.Open };
        rig.Resolves["pinned.example.com"] = [IPAddress.Parse("93.184.216.34")];

        (await rig.Ask(Rig.Connect("pinned.example.com:443"))).Should().StartWith("HTTP/1.1 200");

        rig.Connected.Should().Equal("93.184.216.34:443");
        rig.Lookups.Should().Equal("pinned.example.com");
    }

    [Fact]
    public async Task A_name_that_does_not_resolve_gets_502()
    {
        var rig = new Rig { Grant = Rig.Open };
        rig.Resolves["nothing.example.com"] = [];

        (await rig.Ask(Rig.Connect("nothing.example.com:443"))).Should().StartWith("HTTP/1.1 502");
    }

    #endregion

    #region Relaying

    [Fact]
    public async Task A_tunnel_relays_bytes_both_ways_unchanged_and_ends_when_the_server_ends()
    {
        var rig = new Rig { Grant = Rig.Open };
        var payload = new byte[256 * 1024];
        RandomNumberGenerator.Fill(payload);
        var reply = new byte[300_000];
        RandomNumberGenerator.Fill(reply);

        var (client, done) = await rig.Tunnel(Rig.Connect("example.com:443"));
        var upstream = await rig.NextUpstream();
        await client.Write(payload, cancel);

        var received = new byte[payload.Length];
        await upstream.ReadExactly(received, cancel);
        received.Should().Equal(payload, "a CONNECT tunnel is a blind pipe: the proxy does not read, end or change TLS");

        await upstream.Write(reply, cancel);
        upstream.Socket.Shutdown(SocketShutdown.Send);
        var back = new MemoryStream();
        await client.CopyTo(back, cancel);
        back.ToArray().Should().Equal(reply);
        await done;
    }

    [Fact]
    public async Task A_client_that_finishes_sending_still_gets_the_answer()
    {
        var rig = new Rig { Grant = Rig.Open };

        var (client, done) = await rig.Tunnel(Rig.Connect("example.com:443"));
        var upstream = await rig.NextUpstream();
        await client.Write("request"u8.ToArray(), cancel);
        client.Socket.Shutdown(SocketShutdown.Send);

        var seen = new byte[7];
        await upstream.ReadExactly(seen, cancel);
        (await upstream.Read(new byte[1], cancel)).Should().Be(0, "the half close reaches the server");
        await upstream.Write("answer"u8.ToArray(), cancel);
        upstream.Socket.Shutdown(SocketShutdown.Send);

        using var text = client.Reader();
        (await text.ReadToEndAsync(cancel)).Should().Be("answer");
        await done;
    }

    [Fact]
    public async Task A_plain_http_request_is_sent_on_in_origin_form_without_the_proxy_credentials()
    {
        var rig = new Rig { Grant = Rig.Open };

        var (client, done) = await rig.Tunnel(
            $"POST http://example.com/path?q=1 HTTP/1.1\r\nHost: example.com\r\nProxy-Authorization: {Rig.Basic()}\r\nProxy-Connection: keep-alive\r\nContent-Length: 4\r\nX-Other: kept\r\n\r\nbody");
        var upstream = await rig.NextUpstream();

        var seen = await upstream.ReadSome(cancel);
        seen.Should().StartWith("POST /path?q=1 HTTP/1.1\r\n").And.Contain("Host: example.com").And.Contain("X-Other: kept").And.Contain("Connection: close");
        seen.Should().NotContain("Proxy-Authorization").And.NotContain(Token).And.NotContain("Proxy-Connection");
        seen.Should().EndWith("\r\n\r\nbody");

        upstream.Socket.Shutdown(SocketShutdown.Both);
        upstream.Dispose();
        client.Dispose();
        await done;
    }

    #endregion

    #region Limits

    [Fact]
    public async Task A_sandbox_over_its_connection_limit_gets_429_until_one_ends()
    {
        var rig = new Rig { Grant = Rig.Open, Rules = DeploymentPolicy.SelfHosted with { MaxBrokerConnectionsPerSandbox = 1 } };

        var (first, firstDone) = await rig.Tunnel(Rig.Connect("example.com:443"));
        var upstream = await rig.NextUpstream();

        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 429");

        upstream.Socket.Shutdown(SocketShutdown.Both);
        upstream.Dispose();
        first.Dispose();
        await firstDone;

        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 200");
    }

    [Fact]
    public async Task A_sandbox_that_moved_its_hourly_bytes_gets_429()
    {
        var rig = new Rig { Grant = Rig.Open, Rules = DeploymentPolicy.SelfHosted with { MaxBrokerMegabytesPerSandboxPerHour = 1 } };
        rig.Usage.AddBytes(sandbox, 2 * 1024 * 1024);

        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 429");

        rig.Time.Advance(TimeSpan.FromMinutes(61));
        (await rig.Ask(Rig.Connect("example.com:443"))).Should().StartWith("HTTP/1.1 200", "the hour has passed");
    }

    #endregion

    #region Logging

    [Fact]
    public async Task The_log_holds_host_port_and_counts_and_never_a_path_a_query_a_header_a_body_or_a_token()
    {
        var rig = new Rig { Grant = Rig.Open };

        var (client, done) = await rig.Tunnel(
            $"POST http://example.com/secret-path/xyz?apikey=hunter2 HTTP/1.1\r\nHost: example.com\r\nProxy-Authorization: {Rig.Basic()}\r\nX-Api-Key: header-secret\r\nContent-Length: 11\r\n\r\nbody-secret");
        var upstream = await rig.NextUpstream();
        _ = await upstream.ReadSome(cancel);
        upstream.Socket.Shutdown(SocketShutdown.Both);
        upstream.Dispose();
        client.Dispose();
        await done;

        var log = string.Join('\n', rig.Logs);
        log.Should().Contain("example.com").And.Contain("port 80").And.Contain(sandbox.ToString("D"));
        log.Should().NotContain("secret-path").And.NotContain("hunter2").And.NotContain("header-secret").And.NotContain("body-secret").And.NotContain(Token);
    }

    #endregion

    #region Rig

    /// <summary>One proxy with a settable grant, a fake name server and loopback sockets for both ends.</summary>
    private sealed class Rig
    {
        #region Private Fields

        private readonly Capture log = new();

        private readonly CredentialBrokerOptions options = new() { SignInFailuresPerMinute = 3, IdleSeconds = 20, ConnectSeconds = 5 };

        private readonly ConcurrentQueue<Pipe> upstreams = new();

        private readonly ConcurrentQueue<string> connected = new();

        private readonly ConcurrentQueue<string> lookups = new();

        private DeploymentPolicy rules = DeploymentPolicy.SelfHosted;

        private EgressProxy? proxy;

        #endregion

        #region Constructors

        public Rig() => Time = new FakeTimeProvider(DateTimeOffset.Parse("2026-12-08T12:00:00Z", CultureInfo.InvariantCulture));

        #endregion

        #region Properties

        public static EgressGrant Open { get; } = new(Guid.NewGuid(), sandbox, new NetworkPolicy(NetworkAccess.Open, []));

        public static EgressGrant Off { get; } = new(Guid.NewGuid(), sandbox, new NetworkPolicy(NetworkAccess.Off, []));

        public EgressGrant? Grant { get; set; } = Open;

        public FakeTimeProvider Time { get; }

        public EgressUsage Usage => usage ??= new EgressUsage(Time);

        public DeploymentPolicy Rules
        {
            get => rules;
            set => rules = value;
        }

        public Dictionary<string, IPAddress[]> Resolves { get; } = [];

        public IReadOnlyList<string> Connected => [.. connected];

        public IReadOnlyList<string> Lookups => [.. lookups];

        public IReadOnlyList<string> Logs => log.Lines;

        #endregion

        #region Public Methods

        public static EgressGrant Allowlist(params string[] hosts) => new(Guid.NewGuid(), sandbox, new NetworkPolicy(NetworkAccess.Allowlist, hosts));

        public static string Basic(string token = Token) =>
            $"Basic {Convert.ToBase64String(Encoding.UTF8.GetBytes($"sbx-{sandbox:D}:{token}"))}";

        public static string Connect(string target, string token = Token) =>
            $"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\nProxy-Authorization: {Basic(token)}\r\n\r\n";

        /// <summary>Sends a request and returns what the proxy answered with, up to the end of its head.</summary>
        public async Task<string> Ask(string request, string peer = Peer)
        {
            var (clientSide, proxySide) = await Pipe.Pair();
            var done = Proxy.Serve(proxySide.Stream, peer, cancel);
            await clientSide.Stream.WriteAsync(Encoding.ASCII.GetBytes(request), cancel);
            var head = await clientSide.ReadHead(cancel);
            clientSide.Dispose();

            while (upstreams.TryDequeue(out var upstream))
            {
                upstream.Dispose();
            }

            await done;

            return head;
        }

        /// <summary>Starts a connection with the request. A CONNECT is answered before this returns, and the answer must be a 200.</summary>
        public async Task<(Pipe Client, Task Done)> Tunnel(string request, string peer = Peer)
        {
            var (clientSide, proxySide) = await Pipe.Pair();
            var done = Proxy.Serve(proxySide.Stream, peer, cancel);
            await clientSide.Stream.WriteAsync(Encoding.ASCII.GetBytes(request), cancel);

            if (request.StartsWith("CONNECT ", StringComparison.Ordinal))
            {
                (await clientSide.ReadHead(cancel)).Should().StartWith("HTTP/1.1 200");
            }

            return (clientSide, done);
        }

        public async Task<Pipe> NextUpstream()
        {
            for (var wait = 0; wait < 200; wait++)
            {
                if (upstreams.TryDequeue(out var upstream))
                {
                    return upstream;
                }

                await Task.Delay(25, cancel);
            }

            throw new InvalidOperationException("The proxy never connected upstream.");
        }

        #endregion

        #region Private Methods

        private EgressUsage? usage;

        private EgressProxy Proxy => proxy ??= Build();

        private EgressProxy Build() =>
            new(
                (id, token, _) => Task.FromResult(id == sandbox && token == Token ? Grant : null),
                Options.Create(options),
                Options.Create(new DeploymentPolicyOptions { Rules = rules }),
                Usage,
                Time,
                log.Logger,
                (host, _) =>
                {
                    lookups.Enqueue(host);

                    return Task.FromResult(Resolves.TryGetValue(host, out var found) ? found : [IPAddress.Parse("93.184.216.34")]);
                },
                PrivateAddresses.Contains,
                async (address, port, token) =>
                {
                    connected.Enqueue($"{address}:{port}");
                    var (near, far) = await Pipe.Pair();
                    upstreams.Enqueue(far);

                    return near.Stream;
                });

        #endregion
    }

    /// <summary>A connected loopback pair, so half close is the real thing.</summary>
    private sealed class Pipe : IDisposable
    {
        #region Constructors

        private Pipe(Socket socket) => Socket = socket;

        #endregion

        #region Properties

        public Socket Socket { get; }

        public NetworkStream Stream { get; private set; } = null!;

        #endregion

        #region Public Methods

        public static async Task<(Pipe, Pipe)> Pair()
        {
            using var listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            var connecting = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp);
            await connecting.ConnectAsync(new IPEndPoint(IPAddress.Loopback, ((IPEndPoint)listener.LocalEndpoint).Port), cancel);
            var accepted = await listener.AcceptSocketAsync(cancel);

            return (new Pipe(connecting) { Stream = new NetworkStream(connecting, ownsSocket: false) }, new Pipe(accepted) { Stream = new NetworkStream(accepted, ownsSocket: false) });
        }

        public async Task<string> ReadHead(CancellationToken cancellationToken)
        {
            var seen = new StringBuilder();
            var one = new byte[1];

            while (!seen.ToString().EndsWith("\r\n\r\n", StringComparison.Ordinal))
            {
                if (await Stream.ReadAsync(one, cancellationToken) == 0)
                {
                    break;
                }

                seen.Append((char)one[0]);
            }

            return seen.ToString();
        }

        public async Task<string> ReadSome(CancellationToken cancellationToken)
        {
            var seen = new MemoryStream();
            var buffer = new byte[4096];

            while (!Encoding.ASCII.GetString(seen.ToArray()).Contains("\r\n\r\n", StringComparison.Ordinal)
                || seen.Length < Encoding.ASCII.GetString(seen.ToArray()).IndexOf("\r\n\r\n", StringComparison.Ordinal) + 4 + ExpectedBody(Encoding.ASCII.GetString(seen.ToArray())))
            {
                var read = await Stream.ReadAsync(buffer, cancellationToken);

                if (read == 0)
                {
                    break;
                }

                await seen.WriteAsync(buffer.AsMemory(0, read), cancellationToken);
            }

            return Encoding.ASCII.GetString(seen.ToArray());
        }

        public ValueTask ReadExactly(byte[] buffer, CancellationToken cancellationToken) => Stream.ReadExactlyAsync(buffer, cancellationToken);

        public ValueTask<int> Read(byte[] buffer, CancellationToken cancellationToken) => Stream.ReadAsync(buffer, cancellationToken);

        public ValueTask Write(byte[] buffer, CancellationToken cancellationToken) => Stream.WriteAsync(buffer, cancellationToken);

        public Task CopyTo(Stream destination, CancellationToken cancellationToken) => Stream.CopyToAsync(destination, cancellationToken);

        public void Dispose()
        {
            Stream.Dispose();
            Socket.Dispose();
        }

        public StreamReader Reader() => new(Stream);

        #endregion

        #region Private Methods

        private static int ExpectedBody(string head) =>
            Regex.Match(head, @"Content-Length: (\d+)", RegexOptions.IgnoreCase) is { Success: true } match ? int.Parse(match.Groups[1].Value, CultureInfo.InvariantCulture) : 0;

        #endregion
    }

    private sealed class Capture
    {
        #region Private Fields

        private readonly ConcurrentQueue<string> lines = new();

        #endregion

        #region Constructors

        public Capture() => Logger = new CaptureLogger(lines);

        #endregion

        #region Properties

        public ILogger<EgressProxy> Logger { get; }

        public IReadOnlyList<string> Lines => [.. lines];

        #endregion
    }

    private sealed class CaptureLogger(ConcurrentQueue<string> lines) : ILogger<EgressProxy>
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
