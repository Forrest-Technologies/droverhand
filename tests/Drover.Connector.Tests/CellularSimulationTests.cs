namespace Drover.Connector.Tests;

public sealed class CellularSimulationTests
{
    #region Constants

    private const string AllowedDestination = "test:consenting-endpoint";

    private const string DeviceId = "device-one";

    private const string PlatformCallId = "platform-call-one";

    private const string SpaceId = "space-one";

    #endregion

    #region Tests

    [Fact]
    public void AuthorizedRequestRunsOneOwnedSession()
    {
        var now = new DateTimeOffset(2026, 12, 13, 12, 0, 0, TimeSpan.Zero);
        var simulation = BuildSimulation();
        var request = BuildRequest(now);

        var started = simulation.Start(request, now);
        var activated = simulation.Activate(request.Identity, PlatformCallId);

        started.Should().Be(CellularStartResult.Started);
        activated.Should().BeTrue();
        simulation.State.Should().Be(CellularSimulationState.Active);
        simulation.MediaAttached.Should().BeTrue();
    }

    [Fact]
    public void IdentityAndDestinationPolicyMustBothMatch()
    {
        var now = new DateTimeOffset(2026, 12, 13, 12, 0, 0, TimeSpan.Zero);
        var simulation = BuildSimulation();
        var wrongSpace = BuildRequest(now) with
        {
            Identity = new("space-two", DeviceId),
        };
        var wrongDestination = BuildRequest(now) with
        {
            Destination = "test:unapproved-endpoint",
        };

        simulation.Start(wrongSpace, now).Should().Be(CellularStartResult.UnauthorizedIdentity);
        simulation.Start(wrongDestination, now).Should().Be(CellularStartResult.DestinationDenied);
        simulation.State.Should().Be(CellularSimulationState.Idle);
    }

    [Fact]
    public void ExpiredAndReplayedRequestsAreRejected()
    {
        var now = new DateTimeOffset(2026, 12, 13, 12, 0, 0, TimeSpan.Zero);
        var request = BuildRequest(now);
        var simulation = BuildSimulation();

        simulation.Start(request with { AuthorizationExpiresAt = now }, now)
            .Should().Be(CellularStartResult.AuthorizationExpired);
        simulation.Start(request, now).Should().Be(CellularStartResult.Started);
        simulation.Stop(request.Identity, PlatformCallId).Should().BeTrue();
        simulation.Start(request, now).Should().Be(CellularStartResult.ReplayedRequest);
    }

    [Fact]
    public void StopRequiresExactOwnershipAndCleansUpMedia()
    {
        var now = new DateTimeOffset(2026, 12, 13, 12, 0, 0, TimeSpan.Zero);
        var request = BuildRequest(now);
        var simulation = BuildSimulation();
        simulation.Start(request, now).Should().Be(CellularStartResult.Started);
        simulation.Activate(request.Identity, PlatformCallId).Should().BeTrue();

        simulation.Stop(new("space-two", DeviceId), PlatformCallId).Should().BeFalse();
        simulation.Stop(request.Identity, "platform-call-two").Should().BeFalse();
        simulation.State.Should().Be(CellularSimulationState.Active);
        simulation.MediaAttached.Should().BeTrue();

        simulation.Stop(request.Identity, PlatformCallId).Should().BeTrue();
        simulation.State.Should().Be(CellularSimulationState.Ended);
        simulation.MediaAttached.Should().BeFalse();
        simulation.OwnedPlatformCallId.Should().BeNull();
    }

    [Fact]
    public void ConcurrentReservationIsRejected()
    {
        var now = new DateTimeOffset(2026, 12, 13, 12, 0, 0, TimeSpan.Zero);
        var simulation = BuildSimulation();

        simulation.Start(BuildRequest(now), now).Should().Be(CellularStartResult.Started);
        simulation.Start(BuildRequest(now) with { IdempotencyKey = "request-two" }, now)
            .Should().Be(CellularStartResult.Busy);
    }

    #endregion

    #region Builders

    private static CellularSimulation BuildSimulation() =>
        new(new(SpaceId, DeviceId), [AllowedDestination]);

    private static CellularSimulationRequest BuildRequest(DateTimeOffset now) =>
        new(
            new(SpaceId, DeviceId),
            AllowedDestination,
            PlatformCallId,
            "request-one",
            now.AddMinutes(1));

    #endregion
}


internal sealed class CellularSimulation(CellularSimulationIdentity authorizedIdentity, HashSet<string> allowedDestinations)
{
    #region Private Fields

    private readonly HashSet<string> usedIdempotencyKeys = [];

    private CellularSimulationIdentity? owner;

    #endregion

    #region Properties

    public bool MediaAttached { get; private set; }

    public string? OwnedPlatformCallId { get; private set; }

    public CellularSimulationState State { get; private set; } = CellularSimulationState.Idle;

    #endregion

    #region Public Methods

    public CellularStartResult Start(CellularSimulationRequest request, DateTimeOffset now)
    {
        if (request.Identity != authorizedIdentity)
        {
            return CellularStartResult.UnauthorizedIdentity;
        }

        if (request.AuthorizationExpiresAt <= now)
        {
            return CellularStartResult.AuthorizationExpired;
        }

        if (!allowedDestinations.Contains(request.Destination))
        {
            return CellularStartResult.DestinationDenied;
        }

        if (usedIdempotencyKeys.Contains(request.IdempotencyKey))
        {
            return CellularStartResult.ReplayedRequest;
        }

        if (State is CellularSimulationState.Reserved or CellularSimulationState.Active)
        {
            return CellularStartResult.Busy;
        }

        usedIdempotencyKeys.Add(request.IdempotencyKey);
        owner = request.Identity;
        OwnedPlatformCallId = request.PlatformCallId;
        State = CellularSimulationState.Reserved;
        return CellularStartResult.Started;
    }

    public bool Activate(CellularSimulationIdentity identity, string platformCallId)
    {
        if (State != CellularSimulationState.Reserved || !Owns(identity, platformCallId))
        {
            return false;
        }

        MediaAttached = true;
        State = CellularSimulationState.Active;
        return true;
    }

    public bool Stop(CellularSimulationIdentity identity, string platformCallId)
    {
        if (State is not (CellularSimulationState.Reserved or CellularSimulationState.Active) ||
            !Owns(identity, platformCallId))
        {
            return false;
        }

        MediaAttached = false;
        OwnedPlatformCallId = null;
        owner = null;
        State = CellularSimulationState.Ended;
        return true;
    }

    #endregion

    #region Ownership

    private bool Owns(CellularSimulationIdentity identity, string platformCallId) =>
        owner == identity && OwnedPlatformCallId == platformCallId;

    #endregion
}


internal sealed record CellularSimulationIdentity(string SpaceId, string DeviceId);


internal sealed record CellularSimulationRequest(
    CellularSimulationIdentity Identity,
    string Destination,
    string PlatformCallId,
    string IdempotencyKey,
    DateTimeOffset AuthorizationExpiresAt);


internal enum CellularSimulationState
{
    Idle,
    Reserved,
    Active,
    Ended,
}


internal enum CellularStartResult
{
    Started,
    UnauthorizedIdentity,
    AuthorizationExpired,
    DestinationDenied,
    ReplayedRequest,
    Busy,
}
