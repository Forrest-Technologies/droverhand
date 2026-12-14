namespace Drover.Server.Tests;

public sealed class CellularGrantTests
{
    #region Tests

    [Fact]
    public async Task A_waiting_phone_can_reconnect_cancel_and_time_out_without_stale_delivery()
    {
        var time = new FakeTimeProvider();
        using var services = new ServiceCollection().BuildServiceProvider();
        using var queue = new Drover.Engine.Phone.CellularCalls(time,
            new RunScopes(services.GetRequiredService<IServiceScopeFactory>()), Options.Create(new DeploymentPolicyOptions()));
        var space = Guid.NewGuid();
        var user = Guid.NewGuid();
        var phone = Guid.NewGuid();
        var stamp = Guid.NewGuid();
        var session = Guid.NewGuid();
        using var stopping = new CancellationTokenSource();
        Task<CellularOffer?> Wait(CancellationToken token) =>
            queue.WaitForOffer(space, user, phone, stamp, "fixture", session, true, token);

        var first = Wait(TestContext.Current.CancellationToken);
        first.IsCompleted.Should().BeFalse();
        var second = Wait(stopping.Token);
        (await first).Should().BeNull();
        second.IsCompleted.Should().BeFalse();
        await stopping.CancelAsync();
        var canceled = () => second;
        await canceled.Should().ThrowAsync<OperationCanceledException>();
        var third = Wait(TestContext.Current.CancellationToken);
        time.Advance(TimeSpan.FromSeconds(10));
        (await third).Should().BeNull();
        queue.Ready(space, user).Should().BeTrue();
        time.Advance(TimeSpan.FromSeconds(10));
        queue.Ready(space, user).Should().BeFalse();
    }


    [Fact]
    public void Exact_connector_tenant_and_user_receive_the_configured_offer()
    {
        using var ledger = new PrivateLedger();
        var setup = new GrantSetup(ledger.Path);

        var offer = setup.Endpoint().Offer(setup.Identity);

        offer.Should().Be(new CellularOffer(
            setup.RequestId,
            setup.ConnectorId,
            setup.SpaceId,
            setup.ConnectionId,
            "live-model",
            "voice-one",
            "+12025550123",
            "verified-build",
            setup.Time.GetUtcNow().AddMinutes(5)));
    }

    [Fact]
    public void A_different_tenant_connector_or_user_receives_no_offer()
    {
        using var ledger = new PrivateLedger();
        var setup = new GrantSetup(ledger.Path);
        var endpoint = setup.Endpoint();

        endpoint.Offer(setup.Identity with { SpaceId = Guid.CreateVersion7() }).Should().BeNull();
        endpoint.Offer(setup.Identity with { UserId = Guid.CreateVersion7() }).Should().BeNull();
        endpoint.Offer(setup.Identity with { ConnectorId = Guid.CreateVersion7() }).Should().BeNull();
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(0)]
    [InlineData(11)]
    public void An_expired_or_overlong_grant_receives_no_offer(int expiresInMinutes)
    {
        using var ledger = new PrivateLedger();
        var setup = new GrantSetup(ledger.Path, expiresInMinutes: expiresInMinutes);

        setup.Endpoint().Offer(setup.Identity).Should().BeNull();
    }

    [Fact]
    public void Premium_destinations_and_disabled_configuration_receive_no_offer()
    {
        using var ledger = new PrivateLedger();
        var premium = new GrantSetup(ledger.Path, destination: "+19005550123");
        var disabled = new GrantSetup(ledger.Path, enabled: false);

        premium.Endpoint().Offer(premium.Identity).Should().BeNull();
        disabled.Endpoint().Offer(disabled.Identity).Should().BeNull();
    }

    [Fact]
    public void Hosted_policy_refuses_an_otherwise_valid_operator_grant()
    {
        using var ledger = new PrivateLedger();
        var setup = new GrantSetup(ledger.Path);

        setup.Endpoint(DeploymentPolicy.Hosted).Offer(setup.Identity).Should().BeNull();
    }

    [Fact]
    public void A_consumed_request_stays_consumed_across_fresh_endpoint_instances()
    {
        using var ledger = new PrivateLedger();
        var setup = new GrantSetup(ledger.Path);
        var offer = setup.Endpoint().Offer(setup.Identity)!;

        setup.Endpoint().Consume(offer).Should().BeTrue();
        setup.Endpoint().Consume(offer).Should().BeFalse();
        Directory.EnumerateFiles(ledger.Path, "*.used").Should().ContainSingle();
    }

    #endregion

    #region Test Support

    private sealed class GrantSetup
    {
        #region Private Fields

        private readonly IConfiguration configuration;

        #endregion

        #region Constructors

        public GrantSetup(
            string ledger,
            bool enabled = true,
            string destination = "+12025550123",
            int expiresInMinutes = 5)
        {
            var expires = Time.GetUtcNow().AddMinutes(expiresInMinutes);
            configuration = new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string, string?>
            {
                ["Drover:Cellular:Enabled"] = enabled ? "true" : "false",
                ["Drover:Cellular:SpaceId"] = SpaceId.ToString(),
                ["Drover:Cellular:UserId"] = UserId.ToString(),
                ["Drover:Cellular:ConnectorId"] = ConnectorId.ToString(),
                ["Drover:Cellular:RequestId"] = RequestId.ToString(),
                ["Drover:Cellular:ConnectionId"] = ConnectionId.ToString(),
                ["Drover:Cellular:Model"] = "live-model",
                ["Drover:Cellular:Voice"] = "voice-one",
                ["Drover:Cellular:VerifiedBuild"] = "verified-build",
                ["Drover:Cellular:Destination"] = destination,
                ["Drover:Cellular:ExpiresAt"] = expires.ToString("O", CultureInfo.InvariantCulture),
                ["Drover:Cellular:Ledger"] = ledger,
            }).Build();
            Identity = new ConnectorIdentity(SpaceId, UserId, ConnectorId, Guid.CreateVersion7());
        }

        #endregion

        #region Properties

        public FakeTimeProvider Time { get; } = new(
            DateTimeOffset.Parse("2026-12-14T12:00:00Z", CultureInfo.InvariantCulture));

        public Guid SpaceId { get; } = Guid.CreateVersion7();

        public Guid UserId { get; } = Guid.CreateVersion7();

        public Guid ConnectorId { get; } = Guid.CreateVersion7();

        public Guid RequestId { get; } = Guid.CreateVersion7();

        public Guid ConnectionId { get; } = Guid.CreateVersion7();

        public ConnectorIdentity Identity { get; }

        #endregion

        #region Public Methods

        public CellularEndpoint Endpoint(DeploymentPolicy? policy = null) =>
            new(
                configuration,
                Options.Create(new DeploymentPolicyOptions { Rules = policy ?? DeploymentPolicy.SelfHosted }),
                Time,
                NullLogger<CellularEndpoint>.Instance);

        #endregion
    }


    private sealed class PrivateLedger : IDisposable
    {
        #region Constructors

        public PrivateLedger()
        {
            Path = System.IO.Path.Combine(System.IO.Path.GetTempPath(), $"drover-cellular-{Guid.NewGuid():N}");
            Directory.CreateDirectory(Path);
            if (!OperatingSystem.IsWindows())
            {
                File.SetUnixFileMode(
                    Path,
                    UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
            }
        }

        #endregion

        #region Properties

        public string Path { get; }

        #endregion

        #region Interface Implementations

        public void Dispose()
        {
            if (Directory.Exists(Path))
            {
                Directory.Delete(Path, recursive: true);
            }
        }

        #endregion
    }

    #endregion
}
