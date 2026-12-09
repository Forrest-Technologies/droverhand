namespace Drover.Adapters.Tests;

/// <summary>
/// Runs the sandbox suite against a real Docker engine. The theory is explicit and carries the Live trait, so the
/// normal run and pull request CI never execute it. The engine is the unix socket in DROVER_TEST_DOCKER_ENDPOINT
/// (default <c>unix:///var/run/docker.sock</c>) and the image is DROVER_TEST_DOCKER_IMAGE (default
/// <c>drover-sandbox:local</c>, built by <c>docker compose build sandbox-image</c>); the desktop image is
/// DROVER_TEST_DOCKER_DESKTOP_IMAGE (default <c>drover-sandbox-desktop:local</c>, built by
/// <c>docker compose build sandbox-desktop-image</c>). Run it with:
/// <c>dotnet test --project tests/Drover.Adapters.Tests -- --explicit only --filter-trait "Live=true" --filter-class
/// "*DockerLiveConformanceTests"</c>. Each scenario makes one container and one volume and removes exactly those it
/// made when it ends, pass or fail.
/// <para>
/// With DROVER_TEST_DOCKER_CAPTURE set to a folder, each scenario runs with the rig's fixed ids and writes its
/// exchanges there as a fixture, which is how the files in Fixtures/docker were made.
/// </para>
/// </summary>
[Trait("Live", "true")]
public sealed class DockerLiveConformanceTests : SandboxProviderConformance, IAsyncLifetime
{
    #region Private Fields

    private const string EndpointVariable = "DROVER_TEST_DOCKER_ENDPOINT";

    private const string ImageVariable = "DROVER_TEST_DOCKER_IMAGE";

    private const string DesktopImageVariable = "DROVER_TEST_DOCKER_DESKTOP_IMAGE";

    private const string CaptureVariable = "DROVER_TEST_DOCKER_CAPTURE";

    private readonly List<SandboxCall> calls = [];

    private readonly List<Guid> keys = [];

    private readonly Lock gate = new();

    private ServiceProvider? services;

    private DockerCapture? capture;

    private string? scenarioName;

    #endregion

    #region Properties

    /// <summary>The scenarios for what the provider claims.</summary>
    public static TheoryData<string> Claimed { get; } = ScenariosFor(DockerRig.Claims());

    #endregion

    #region Public Methods

    [Theory(Explicit = true)]
    [MemberData(nameof(Claimed))]
    public Task Passes_against_the_live_engine(string scenario) => RunScenario(scenario);

    /// <summary>
    /// A stopped sandbox whose container a host-wide prune removed comes back with its home folder. The prune is the
    /// engine's own (POST /containers/prune), limited by label to this sandbox so nothing else on the engine is touched.
    /// </summary>
    [Fact(Explicit = true)]
    public async Task A_stopped_sandbox_keeps_its_home_through_a_container_prune()
    {
        var cancel = TestContext.Current.CancellationToken;
        var subject = Start("survives_a_container_prune");
        var provider = subject.Provider;
        var handle = await provider.Create(subject.Spec, cancel);
        await provider.WriteFile(handle, "notes/kept.txt", new MemoryStream("still here"u8.ToArray()), cancel);
        await provider.Pause(handle, cancel);

        var client = services!.GetRequiredService<IHttpClientFactory>().CreateClient(DockerSandboxProvider.ClientName);
        var filters = Uri.EscapeDataString(JsonSerializer.Serialize(new Dictionary<string, string[]> { ["label"] = [$"drover.key={subject.Spec.IdempotencyKey:D}"] }));
        using var pruned = await client.PostAsync(new Uri($"/containers/prune?filters={filters}", UriKind.Relative), null, cancel);
        var report = await pruned.Content.ReadAsStringAsync(cancel);
        Note($"Prune: HTTP {(int)pruned.StatusCode} {report}");
        using var inspected = await client.GetAsync(new Uri($"/containers/{handle.ProviderSandboxId}/json", UriKind.Relative), cancel);
        inspected.StatusCode.Should().Be(HttpStatusCode.NotFound, "the prune removed the stopped container");

        (await provider.Describe(handle, cancel)).State.Should().Be(ProviderSandboxState.Paused);
        var resumed = await provider.Resume(handle, TimeSpan.FromMinutes(2), cancel);
        await using var read = await provider.ReadFile(resumed, "notes/kept.txt", cancel);
        using var reader = new StreamReader(read);
        var text = await reader.ReadToEndAsync(cancel);
        Note($"After the prune and a resume, notes/kept.txt reads: {text}");

        text.Should().Be("still here");
        resumed.WasPaused.Should().BeTrue();
    }

    public async ValueTask InitializeAsync()
    {
        capture = Environment.GetEnvironmentVariable(CaptureVariable) is { Length: > 0 } ? new DockerCapture() : null;

        var collection = new ServiceCollection();
        collection.AddLogging();
        collection.AddDockerSandboxProvider(
            options =>
            {
                options.Endpoint = Environment.GetEnvironmentVariable(EndpointVariable) ?? "unix:///var/run/docker.sock";
                options.Image = Environment.GetEnvironmentVariable(ImageVariable) ?? DockerRig.Image;
                options.DesktopImage = Environment.GetEnvironmentVariable(DesktopImageVariable) ?? DockerRig.DesktopImage;
            },
            _ => LocalEngineHandler());
        var client = collection.AddHttpClient(DockerSandboxProvider.ClientName).AddHttpMessageHandler(() => new CallTap(this));

        if (capture is not null)
        {
            client.AddHttpMessageHandler(capture.Tap);
            collection.AddSingleton<IExecConnector>(provider => capture.Wrap(new SocketExecConnector(
                DockerEndpoint.Parse(provider.GetRequiredService<IOptions<DockerOptions>>().Value.Endpoint))));
        }

        services = collection.BuildServiceProvider();

        if (capture is not null)
        {
            // A container left by an earlier run would change what the engine answers, so a capture starts without one.
            using (capture.Pause())
            {
                await Remove(DockerRig.ContainerName);
            }
        }
    }

    public async ValueTask DisposeAsync()
    {
        if (services is null)
        {
            return;
        }

        using (capture?.Pause())
        {
            foreach (var key in keys)
            {
                await Remove($"drover-{key:N}");
            }

            var client = services.GetRequiredService<IHttpClientFactory>().CreateClient(DockerSandboxProvider.ClientName);

            if (capture is not null && Environment.GetEnvironmentVariable(CaptureVariable) is { Length: > 0 } folder && scenarioName is not null)
            {
                using var response = await client.GetAsync(new Uri("/version", UriKind.Relative), CancellationToken.None);
                using var version = JsonDocument.Parse(await response.Content.ReadAsStringAsync(CancellationToken.None));
                var root = version.RootElement;
                var api = root.GetProperty("ApiVersion").GetString();
                var platform = $"{root.GetProperty("Os").GetString()}/{root.GetProperty("Arch").GetString()}";
                var others = root.TryGetProperty("Components", out var components)
                    ? components.EnumerateArray()
                        .Where(component => component.GetProperty("Name").GetString() != "Engine")
                        .Select(component => $"{component.GetProperty("Name").GetString()} {component.GetProperty("Version").GetString()}")
                    : [];
                var engine = $"Docker Engine {root.GetProperty("Version").GetString()} (API {api}, {platform}; {string.Join(", ", others)})";
                capture.Write(folder, scenarioName, engine);
            }
        }

        await services.DisposeAsync();
    }

    #endregion

    #region Adapter Hooks

    protected override SandboxUnderTest Start(string scenario)
    {
        scenarioName = scenario;
        var spec = capture is not null
            ? DockerRig.Spec()
            : new SandboxSpec
            {
                SpaceId = Guid.NewGuid(),
                SharingGroupId = Guid.NewGuid(),
                IdempotencyKey = Guid.NewGuid(),
                Network = new NetworkPolicy(NetworkAccess.Off, []),
                IdleTimeout = TimeSpan.FromMinutes(2),
            };
        keys.Add(spec.IdempotencyKey);
        Note($"Scenario {scenario}, container drover-{spec.IdempotencyKey:N}");

        var provider = services!.GetRequiredService<ISandboxProvider>();
        var desktop = DockerRig.DesktopSpec(provider, capture is not null ? spec : spec with { IdempotencyKey = Guid.NewGuid() });

        if (desktop is not null)
        {
            keys.Add(desktop.IdempotencyKey);
        }

        return new SandboxUnderTest(
            provider,
            spec,
            desktop,
            capture is not null ? DockerRig.WorkFolder : "/home/user/drover-conformance",
            Calls,
            duration => Task.Delay(duration, TestContext.Current.CancellationToken));
    }

    #endregion

    #region Private Methods

    private IReadOnlyList<SandboxCall> Calls()
    {
        lock (gate)
        {
            return [.. calls];
        }
    }

    private async Task Remove(string name)
    {
        var client = services!.GetRequiredService<IHttpClientFactory>().CreateClient(DockerSandboxProvider.ClientName);
        using var container = await client.DeleteAsync(new Uri($"/containers/{name}?force=true&v=true", UriKind.Relative));
        using var volume = await client.DeleteAsync(new Uri($"/volumes/{name}?force=true", UriKind.Relative));
        Note($"Cleanup of {name}: container HTTP {(int)container.StatusCode}, volume HTTP {(int)volume.StatusCode}");
    }

    /// <summary>The live run reaches a local engine, so its handler is not the server's outbound-checked one.</summary>
#pragma warning disable RS0030
    private static HttpClientHandler LocalEngineHandler() => new();
#pragma warning restore RS0030

    private static void Note(string message) => TestContext.Current.SendDiagnosticMessage(message);

    #endregion

    #region Call Tap

    private sealed class CallTap(DockerLiveConformanceTests owner) : DelegatingHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            lock (owner.gate)
            {
                owner.calls.Add(RecordedHandler.SandboxCallOf(request.Method, request.RequestUri!));
            }

            return base.SendAsync(request, cancellationToken);
        }
    }

    #endregion
}
