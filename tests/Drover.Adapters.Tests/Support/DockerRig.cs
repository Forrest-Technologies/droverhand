namespace Drover.Adapters.Tests.Support;

/// <summary>The Docker adapter wired to a fixture in Fixtures/docker, with the recorded transports kept for wire checks.</summary>
internal sealed record DockerRigged(SandboxUnderTest Subject, RecordedHandler Handler, RecordedExecConnector Connector);

internal static class DockerRig
{
    #region Constants

    /// <summary>The token the rig's provider makes, so the label hash a fixture holds matches what the adapter checks.</summary>
    public const string Token = "fixture-docker-token";

    /// <summary>What a fixture holds in place of the token's hash label, so no 64-digit hex string sits beside a token label.</summary>
    public const string TokenHashPlaceholder = "0000000000000000000000000000000000000000000000000000000000000001";

    /// <summary>The hash the adapter puts in the label for <see cref="Token"/>.</summary>
    public static readonly string TokenHash = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(Token)));

    public const string WorkFolder = "/home/user/probe";

    /// <summary>The settings the captured fixtures were made with.</summary>
    public const string Endpoint = "tcp://docker-proxy:2375";

    public const string Image = "drover-sandbox:local";

    public const string DesktopImage = "drover-sandbox-desktop:local";

    public static readonly Guid SpaceId = E2BRig.SpaceId;

    public static readonly Guid SharingGroupId = E2BRig.SharingGroupId;

    public static Guid IdempotencyKey { get; } = E2BRig.IdempotencyKey;

    #endregion

    #region Public Methods

    public static string ContainerName => $"drover-{IdempotencyKey:N}";

    public static SandboxSpec Spec() =>
        new()
        {
            SpaceId = SpaceId,
            SharingGroupId = SharingGroupId,
            IdempotencyKey = IdempotencyKey,
            Network = new NetworkPolicy(NetworkAccess.Off, []),
            IdleTimeout = TimeSpan.FromMinutes(2),
        };

    /// <summary>A spec with a screen, set up the way the engine asks for one (the display in the environment), or null when no desktop is claimed.</summary>
    public static SandboxSpec? DesktopSpec(ISandboxProvider provider, SandboxSpec? spec = null) =>
        provider.Capabilities.Desktop
            ? (spec ?? Spec()) with { Desktop = true, Environment = new Dictionary<string, string> { ["DISPLAY"] = ":0" } }
            : null;

    /// <summary>
    /// What a conformance scenario needs of the options. The refusal scenario runs without a desktop image, to have a
    /// screen the adapter does not claim; its recorded answers were captured that way.
    /// </summary>
    public static Action<DockerOptions>? ForScenario(string scenario) =>
        scenario == SandboxScenarios.RefusesWhatItDoesNotClaim ? options => options.DesktopImage = string.Empty : null;

    public static DockerRigged Start(
        string fixtureName,
        Action<DockerOptions>? configure = null,
        TimeProvider? time = null,
        ILogger<DockerSandboxProvider>? logger = null) =>
        Start(
            RecordedFixture.Load("docker", fixtureName, new Dictionary<string, string> { [TokenHashPlaceholder] = TokenHash }),
            configure,
            time,
            logger);

    public static DockerRigged Start(
        RecordedFixture fixture,
        Action<DockerOptions>? configure = null,
        TimeProvider? time = null,
        ILogger<DockerSandboxProvider>? logger = null)
    {
        var handler = new RecordedHandler(fixture);
        var connector = new RecordedExecConnector(fixture);
        var provider = Provider(new EngineClients(new FixtureHttpClientFactory(handler)), connector, configure, time, logger);

        return new DockerRigged(
            new SandboxUnderTest(provider, Spec(), DesktopSpec(provider), WorkFolder, handler.Calls, E2BRig.NoWait),
            handler,
            connector);
    }

    public static DockerSandboxProvider Provider(
        IHttpClientFactory httpClients,
        IExecConnector connector,
        Action<DockerOptions>? configure = null,
        TimeProvider? time = null,
        ILogger<DockerSandboxProvider>? logger = null,
        Func<string>? newToken = null)
    {
        var options = new DockerOptions { Endpoint = Endpoint, Image = Image, DesktopImage = DesktopImage };
        configure?.Invoke(options);

        return new(
            httpClients,
            connector,
            Options.Create(options),
            time ?? TimeProvider.System,
            logger ?? NullLogger<DockerSandboxProvider>.Instance,
            newToken ?? (() => Token));
    }

    /// <summary>What the adapter claims with these options, read without a fixture or an engine.</summary>
    public static SandboxCapabilities Claims(Action<DockerOptions>? configure = null)
    {
        var nothing = new RecordedFixture { Provenance = "hand-written", Note = "hand-written: no answers.", Exchanges = [] };

        return Provider(new EngineClients(new FixtureHttpClientFactory(new RecordedHandler(nothing))), new RecordedExecConnector(nothing), configure)
            .Capabilities;
    }

    /// <summary>A handle for the fixtures' sandbox, as the broker would build it from a row.</summary>
    public static SandboxHandle Handle() => new(ContainerName, SpaceId, SharingGroupId, Token);

    #endregion
}

/// <summary>Gives each recorded client the engine's base address, which the server's registration sets on the real one.</summary>
internal sealed class EngineClients(IHttpClientFactory inner) : IHttpClientFactory
{
    #region Interface Implementations

    public HttpClient CreateClient(string name)
    {
        var client = inner.CreateClient(name);
        client.BaseAddress = DockerEndpoint.Parse(DockerRig.Endpoint).BaseAddress;

        return client;
    }

    #endregion
}
