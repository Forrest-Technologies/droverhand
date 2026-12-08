namespace Drover.Server.Tests.Support;

/// <summary>
/// One server over one database for one test. Setup works only once per database, and sign-in changes lockout
/// counts, so tests do not share a server.
/// </summary>
public abstract class ServerTestBase(PostgresServer postgres) : IAsyncLifetime
{
    #region Private Fields

    private readonly string keyRing = Path.Combine(Path.GetTempPath(), $"drover-keys-{Guid.NewGuid():N}");

    private TestDatabase database = null!; // set first thing in InitializeAsync

    private DroverFactory factory = null!; // set first thing in InitializeAsync

    private ServerRelay? relay;

    #endregion

    #region Properties

    protected LogCapture Logs { get; } = new();

    protected AdjustableTimeProvider Time { get; } = new();

    protected HashCounter Hashes { get; } = new();

    protected IServiceProvider Services => factory.Services;

    protected string KeyRingPath => keyRing;

    protected string AppConnectionString => database.AppConnectionString;

    /// <summary>The superuser connection, for a test that changes the database itself.</summary>
    protected string AdminConnectionString => database.AdminConnectionString;

    protected static CancellationToken Token => TestContext.Current.CancellationToken;

    /// <summary>Configuration for the server under test. The sign-in rate limit is out of the way unless a test asks.</summary>
    protected virtual IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>
    {
        ["Drover:SignInRateLimit:PermitLimit"] = "1000",
    };

    #endregion

    #region Interface Implementations

    public async ValueTask InitializeAsync()
    {
        database = await postgres.CreateDatabase();
        factory = new DroverFactory(database, keyRing, Logs, Time, Hashes, Settings, configure: ConfigureServices, listsTestKinds: true);
    }

    /// <summary>
    /// Stops the server as a deployment would and starts a new one over the same database and key ring. Clients made
    /// before the restart belong to the old server; a relay made with <see cref="NewRelay"/> follows the new one.
    /// </summary>
    protected async Task RestartServer()
    {
        relay?.Detach();
        await factory.DisposeAsync();
        factory = new DroverFactory(database, keyRing, Logs, Time, Hashes, Settings, configure: ConfigureServices, listsTestKinds: true);
        _ = factory.Services;
        relay?.Attach(factory.Server.CreateHandler());
    }

    /// <summary>
    /// An HTTP client for code under test (the typed API client), signed in as the person <paramref name="signedIn"/>
    /// is. It reaches whichever server is running now, and fails like a dead network while none is.
    /// </summary>
    protected HttpClient NewRelay(ApiClient signedIn)
    {
        relay = new ServerRelay(signedIn);
        relay.Attach(factory.Server.CreateHandler());

        // The banned constructor guards outbound calls in the product. This client reaches only the in-process test server.
#pragma warning disable RS0030
        return new HttpClient(relay) { BaseAddress = new Uri("https://localhost/") };
#pragma warning restore RS0030
    }

    public async ValueTask DisposeAsync()
    {
        await factory.DisposeAsync();
        await database.DisposeAsync();

        foreach (var folder in new[] { keyRing, DroverFactory.FilesPath(keyRing) }.Where(Directory.Exists))
        {
            Directory.Delete(folder, recursive: true);
        }

        GC.SuppressFinalize(this);
    }

    #endregion

    #region Test Setup

    /// <summary>Lets a test replace or add services in the server under test.</summary>
    protected virtual void ConfigureServices(IServiceCollection services)
    {
    }

    protected ApiClient NewClient(string? remoteIp = null, string scheme = "https")
    {
        var http = factory.CreateClient(new WebApplicationFactoryClientOptions
        {
            BaseAddress = new Uri($"{scheme}://localhost"),
            HandleCookies = false,
            AllowAutoRedirect = false,
        });
        return new ApiClient(http) { RemoteIp = remoteIp };
    }

    /// <summary>
    /// A plain HTTP client for the server under test, as another system that has no session and no antiforgery token
    /// would use.
    /// </summary>
    protected HttpClient NewOutsideClient() =>
        factory.CreateClient(new WebApplicationFactoryClientOptions
        {
            BaseAddress = new Uri("https://localhost"),
            HandleCookies = false,
            AllowAutoRedirect = false,
        });

    protected DroverFactory NewPeerServer(AdjustableTimeProvider? time = null) =>
        new(database, keyRing, Logs, time ?? Time, Hashes, Settings, configure: ConfigureServices, listsTestKinds: true);

    protected DroverFactory NewPeerServer(
        IReadOnlyDictionary<string, string?> settings,
        AdjustableTimeProvider? time = null) =>
        new(database, keyRing, Logs, time ?? Time, Hashes, settings, configure: ConfigureServices, listsTestKinds: true);

    protected static ApiClient NewClient(DroverFactory peer, string? remoteIp = null, string scheme = "https")
    {
        var http = peer.CreateClient(new WebApplicationFactoryClientOptions
        {
            BaseAddress = new Uri($"{scheme}://localhost"),
            HandleCookies = false,
            AllowAutoRedirect = false,
        });
        return new ApiClient(http) { RemoteIp = remoteIp };
    }

    /// <summary>A WebSocket client for the server under test. The caller adds the headers a browser or an app would send.</summary>
    protected Microsoft.AspNetCore.TestHost.WebSocketClient NewSocketClient() => factory.Server.CreateWebSocketClient();

    /// <summary>Creates the first account through the API, with the code from the log.</summary>
    protected async Task<(ApiClient Client, SessionResponse Session, string Password)> SetUpFirstAccount(
        string email = "owner@example.test")
    {
        var client = NewClient("127.0.0.1");
        var password = NewPassword();
        var code = Services.GetRequiredService<SetupCode>().Display;
        var response = await client.Post("/api/setup", new SetupRequest(email, "Owner", password, code));
        response.StatusCode.Should().Be(HttpStatusCode.Created);
        var session = (await response.Content.ReadFromJsonAsync<SessionResponse>(Token))!;
        return (client, session, password);
    }

    /// <summary>Another person with a personal space of their own, made the way the first account is.</summary>
    protected async Task<(string Email, string Password, Guid UserId, Guid SpaceId)> SeedPerson(string name)
    {
        var email = $"{name}@example.test";
        var password = NewPassword();
        var userId = Guid.CreateVersion7();
        var spaceId = Guid.CreateVersion7();
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        var db = provider.GetRequiredService<DroverDbContext>();
        var created = await provider.GetRequiredService<UserManager<User>>().CreateAsync(
            new User { Id = userId, UserName = email, Email = email, DisplayName = name },
            password);
        created.Succeeded.Should().BeTrue();
        db.Spaces.Add(new Space { Id = spaceId, Kind = SpaceKind.Personal, Name = name, Slug = $"personal-{spaceId:N}" });
        db.Memberships.Add(new Membership { SpaceId = spaceId, UserId = userId, Role = MembershipRole.Owner });
        await work.Commit(Token);
        return (email, password, userId, spaceId);
    }

    /// <summary>Adds a person to an existing space with the given role, and returns their credentials.</summary>
    protected async Task<(string Email, string Password, Guid UserId)> SeedMember(Guid spaceId, string name, MembershipRole role)
    {
        var email = $"{name}@example.test";
        var password = NewPassword();
        var userId = Guid.CreateVersion7();
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        var created = await provider.GetRequiredService<UserManager<User>>().CreateAsync(
            new User { Id = userId, UserName = email, Email = email, DisplayName = name },
            password);
        created.Succeeded.Should().BeTrue();
        provider.GetRequiredService<DroverDbContext>().Memberships.Add(
            new Membership { SpaceId = spaceId, UserId = userId, Role = role });
        await work.Commit(Token);
        return (email, password, userId);
    }

    /// <summary>Stores a secret the way a service would, inside a tenant scope, and returns its id.</summary>
    protected async Task<Guid> SeedSecret(Guid spaceId, Guid userId, string value)
    {
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        var id = await provider.GetRequiredService<ISecretVault>().Store(SecretKind.ModelKey, value, null, Token);
        await work.Commit(Token);
        return id;
    }

    protected static string NewPassword() => $"pw-{Convert.ToHexString(RandomNumberGenerator.GetBytes(12))}";

    #endregion
}
