namespace Drover.Server.Tests.Phone;

/// <summary>
/// The space's phone connections through their routes over real PostgreSQL. The providers are scripted doubles: this is
/// about what the routes allow, isolate, and store, never about calling a phone. A tenant scope opened while a provider
/// is asked would be a bug, so the double records whether one was. Every value here is a sample.
/// </summary>
public sealed class PhoneConnectionEndpointTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string SecondKind = "scripted_phone_two";

    private readonly ScriptedPhoneCallerProvider scripted = new();

    private readonly ScriptedPhoneCallerProvider secondScripted = new(
        SecondKind,
        "Scripted phone two",
        PhoneCapabilities.Calls | PhoneCapabilities.Sms);

    private readonly CapturingLoggerProvider logs = new();

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IPhoneCallerProvider>(scripted);
        services.AddSingleton<IPhoneCallerProvider>(secondScripted);
        services.AddSingleton<ILoggerProvider>(logs);
    }

    #endregion

    #region The Happy Path

    [Fact]
    public async Task Admin_can_connect_test_replace_key_and_disconnect_bland_without_returning_secret()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner.Email, owner.Password);
        var key = Key();
        var newKey = Key();
        var kind = ScriptedPhoneCallerProvider.ConnectionKind;

        var set = await client.Post(Route(owner.SpaceId), Connect(kind, key));
        var setBody = await set.Content.ReadAsStringAsync(Token);
        set.StatusCode.Should().Be(HttpStatusCode.OK);
        setBody.Should().Contain("\"hasKey\":true").And.NotContain(key);

        var tested = await client.Post($"{Route(owner.SpaceId)}/{kind}/test", new { });
        var result = (await tested.Content.ReadFromJsonAsync<PhoneConnectionTestResponse>(Token))!;
        result.Succeeded.Should().BeTrue();
        result.Connection.Status.Should().Be("ready");
        result.Connection.TestedAt.Should().NotBeNull();
        result.Connection.Tools.Should().Equal("Place a phone call", "Check a phone call", "Read a call transcript");

        var replaced = await client.Post($"{Route(owner.SpaceId)}/{kind}/key", new ReplacePhoneKeyRequest(newKey));
        var replacedBody = await Send<PhoneConnectionResponse>(Task.FromResult(replaced), HttpStatusCode.OK);
        replacedBody.Status.Should().Be("pending");
        replacedBody.TestedAt.Should().BeNull();
        replacedBody.HasKey.Should().BeTrue();
        replacedBody.Tools.Should().BeEmpty("tools are offered only when the connection is ready");

        var retested = await client.Post($"{Route(owner.SpaceId)}/{kind}/test", new { });
        (await retested.Content.ReadAsStringAsync(Token)).Should().NotContain(newKey);

        var read = await client.Get(Route(owner.SpaceId));
        var state = (await read.Content.ReadFromJsonAsync<PhoneConnectionViewResponse>(Token))!;
        var connection = state.Connections.Should().ContainSingle().Subject;
        connection.HasKey.Should().BeTrue();
        connection.Status.Should().Be("ready");
        connection.Tools.Should().Equal("Place a phone call", "Check a phone call", "Read a call transcript");
        state.PhoneCallsAllowed.Should().BeTrue();
        (await read.Content.ReadAsStringAsync(Token)).Should().NotContain(newKey);

        var disconnected = await client.Delete($"{Route(owner.SpaceId)}/{kind}");
        disconnected.StatusCode.Should().Be(HttpStatusCode.NoContent);
        var after = (await (await client.Get(Route(owner.SpaceId))).Content.ReadFromJsonAsync<PhoneConnectionViewResponse>(Token))!;
        after.Connections.Should().BeEmpty();

        HttpResponseMessage[] allResponses = [set, tested, replaced, retested, read, disconnected];
        var bodies = allResponses.Select(response => response.Content.ReadAsStringAsync(Token));
        (await Task.WhenAll(bodies)).Should().OnlyContain(body => !body.Contains(key) && !body.Contains(newKey));

        var audit = await ReadAudit(owner.SpaceId, owner.UserId);
        audit.Select(entry => entry.Action).Should().Equal(
            "phone_caller.connected", "phone_caller.key_replaced", "phone_caller.disconnected");
        audit.Should().OnlyContain(entry => !entry.Data.GetRawText().Contains(key) && !entry.Data.GetRawText().Contains(newKey));
        logs.Entries.Should().OnlyContain(line => !line.Contains(key, StringComparison.Ordinal) && !line.Contains(newKey, StringComparison.Ordinal));
        scripted.Tests.Should().OnlyContain(test => !test.ScopeOpen, "no tenant scope is open while the provider answers");
        scripted.Tests.Should().OnlyContain(test => test.Key == key || test.Key == newKey);
    }

    [Fact]
    public async Task A_space_can_connect_two_phone_provider_kinds_but_not_the_same_kind_twice()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner.Email, owner.Password);

        var first = await Send<PhoneConnectionResponse>(
            client.Post(Route(owner.SpaceId), Connect(ScriptedPhoneCallerProvider.ConnectionKind)),
            HttpStatusCode.OK);
        var second = await Send<PhoneConnectionResponse>(
            client.Post(Route(owner.SpaceId), Connect(SecondKind)),
            HttpStatusCode.OK);
        var duplicate = await client.Post(Route(owner.SpaceId), Connect(ScriptedPhoneCallerProvider.ConnectionKind));

        first.Kind.Should().Be(ScriptedPhoneCallerProvider.ConnectionKind);
        second.Kind.Should().Be(SecondKind);
        duplicate.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await Title(duplicate)).Should().Contain("already connected");

        var state = await Send<PhoneConnectionViewResponse>(client.Get(Route(owner.SpaceId)), HttpStatusCode.OK);
        state.Connections.Select(connection => connection.Kind)
            .Should().Equal(ScriptedPhoneCallerProvider.ConnectionKind, SecondKind);

        var tested = await Send<PhoneConnectionTestResponse>(
            client.Post($"{Route(owner.SpaceId)}/{ScriptedPhoneCallerProvider.ConnectionKind}/test", new { }),
            HttpStatusCode.OK);
        tested.Succeeded.Should().BeTrue();

        var afterTest = await Send<PhoneConnectionViewResponse>(client.Get(Route(owner.SpaceId)), HttpStatusCode.OK);
        afterTest.Connections.Single(connection => connection.Kind == ScriptedPhoneCallerProvider.ConnectionKind)
            .Tools.Should().Equal("Place a phone call", "Check a phone call", "Read a call transcript");
        afterTest.Connections.Single(connection => connection.Kind == SecondKind)
            .Tools.Should().BeEmpty("the second provider has not passed its test yet");
    }

    #endregion

    #region Who May Call

    [Fact]
    public async Task Member_can_read_connection_status_but_cannot_modify_key()
    {
        var owner = await SeedPerson("owner");
        var ownerClient = await SignIn(owner.Email, owner.Password);
        var kind = ScriptedPhoneCallerProvider.ConnectionKind;
        await Send<PhoneConnectionResponse>(ownerClient.Post(Route(owner.SpaceId), Connect(kind)), HttpStatusCode.OK);
        var member = await SeedMember(owner.SpaceId, "member", MembershipRole.Member);
        var memberClient = await SignIn(member.Email, member.Password);

        var read = await Send<PhoneConnectionViewResponse>(memberClient.Get(Route(owner.SpaceId)), HttpStatusCode.OK);
        var set = await memberClient.Post(Route(owner.SpaceId), Connect(SecondKind, Key()));
        var replace = await memberClient.Post($"{Route(owner.SpaceId)}/{kind}/key", new ReplacePhoneKeyRequest(Key()));
        var test = await memberClient.Post($"{Route(owner.SpaceId)}/{kind}/test", new { });
        var disconnect = await memberClient.Delete($"{Route(owner.SpaceId)}/{kind}");

        read.Connections.Should().ContainSingle().Which.HasKey.Should().BeTrue();
        read.PhoneCallsAllowed.Should().BeTrue();
        HttpStatusCode[] statuses = [set.StatusCode, replace.StatusCode, test.StatusCode, disconnect.StatusCode];
        statuses.Should().OnlyContain(status => status == HttpStatusCode.Forbidden);
    }

    [Fact]
    public async Task Other_space_receives_404_on_phone_connection_routes()
    {
        var alice = await SeedPerson("alice");
        var aliceClient = await SignIn(alice.Email, alice.Password);
        var kind = ScriptedPhoneCallerProvider.ConnectionKind;
        await Send<PhoneConnectionResponse>(aliceClient.Post(Route(alice.SpaceId), Connect(kind)), HttpStatusCode.OK);
        var bob = await SeedPerson("bob");
        var bobClient = await SignIn(bob.Email, bob.Password);

        HttpResponseMessage[] responses =
        [
            await bobClient.Get(Route(alice.SpaceId)),
            await bobClient.Post(Route(alice.SpaceId), Connect(kind)),
            await bobClient.Post($"{Route(alice.SpaceId)}/{kind}/key", new ReplacePhoneKeyRequest(Key())),
            await bobClient.Post($"{Route(alice.SpaceId)}/{kind}/test", new { }),
            await bobClient.Delete($"{Route(alice.SpaceId)}/{kind}"),
        ];
        var own = await Send<PhoneConnectionViewResponse>(bobClient.Get(Route(bob.SpaceId)), HttpStatusCode.OK);

        responses.Select(response => response.StatusCode).Should().OnlyContain(status => status == HttpStatusCode.NotFound);
        own.Connections.Should().BeEmpty("Bob's space has none, and Alice's is not visible from it");
    }

    #endregion

    #region Refused Requests

    [Fact]
    public async Task Connecting_with_an_unknown_kind_is_refused()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner.Email, owner.Password);

        var refused = await client.Post(Route(owner.SpaceId), new SetPhoneConnectionRequest("not_a_kind", Key()));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(refused)).Should().Contain("not available on this server");
    }

    [Fact]
    public async Task Connecting_without_a_key_is_refused_with_the_reason()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner.Email, owner.Password);

        var refused = await client.Post(Route(owner.SpaceId), new SetPhoneConnectionRequest(ScriptedPhoneCallerProvider.ConnectionKind, null));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(refused)).Should().Contain("key");
    }

    #endregion

    #region Private Methods

    private static string Route(Guid spaceId) => $"/api/spaces/{spaceId}/phone-connections";

    private static string Key() => $"test-phone-key-{Guid.NewGuid():N}";

    private static SetPhoneConnectionRequest Connect(string kind, string? key = null) =>
        new(kind, key ?? Key());

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private static async Task<T> Send<T>(Task<HttpResponseMessage> request, HttpStatusCode expected)
    {
        var response = await request;
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private Task<List<AuditLogEntry>> ReadAudit(Guid spaceId, Guid userId) =>
        InSpace(spaceId, userId, services => services.GetRequiredService<DroverDbContext>().AuditLog
            .Where(entry => entry.TargetKind == AuditTargets.PhoneCaller)
            .OrderBy(entry => entry.Id)
            .ToListAsync(Token));

    private async Task<T> InSpace<T>(Guid spaceId, Guid userId, Func<IServiceProvider, Task<T>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var result = await work(scope.ServiceProvider);
        await tenant.Commit(Token);
        return result;
    }

    #endregion

    #region Nested Types

    private sealed class CapturingLoggerProvider : ILoggerProvider
    {
        #region Private Fields

        private readonly ConcurrentQueue<string> entries = new();

        #endregion

        #region Properties

        public IReadOnlyList<string> Entries => [.. entries];

        #endregion

        #region Interface Implementations

        public ILogger CreateLogger(string categoryName) => new CapturingLogger(entries);

        public void Dispose()
        {
        }

        #endregion
    }

    private sealed class CapturingLogger(ConcurrentQueue<string> entries) : ILogger
    {
        #region Interface Implementations

        public IDisposable? BeginScope<TState>(TState state)
            where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(
            LogLevel logLevel,
            EventId eventId,
            TState state,
            Exception? exception,
            Func<TState, Exception?, string> formatter)
        {
            var message = formatter(state, exception);
            entries.Enqueue(exception is null ? message : $"{message} {exception}");
        }

        #endregion
    }

    #endregion
}


/// <summary>The same routes on a server whose operator turned phone calls off (deployment rule AllowPhoneCalls).</summary>
public sealed class PhoneConnectionDisabledTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly ScriptedPhoneCallerProvider scripted = new();

    #endregion

    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        [$"Drover:Policy:Rules:{nameof(DeploymentPolicy.AllowPhoneCalls)}"] = "false",
    };

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IPhoneCallerProvider>(scripted);

    #endregion

    #region Tests

    [Fact]
    public async Task Phone_connection_routes_refuse_when_allow_phone_calls_is_false()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner.Email, owner.Password);
        var kind = ScriptedPhoneCallerProvider.ConnectionKind;

        var set = await client.Post(Route(owner.SpaceId), new SetPhoneConnectionRequest(kind, Key()));
        var replaceKey = await client.Post($"{Route(owner.SpaceId)}/{kind}/key", new ReplacePhoneKeyRequest(Key()));
        var test = await client.Post($"{Route(owner.SpaceId)}/{kind}/test", new { });
        var disconnect = await client.Delete($"{Route(owner.SpaceId)}/{kind}");
        var read = await client.Get(Route(owner.SpaceId));

        HttpResponseMessage[] refused = [set, replaceKey, test, disconnect];
        foreach (var response in refused)
        {
            response.StatusCode.Should().Be(HttpStatusCode.BadRequest);
            (await Title(response)).Should().Contain(nameof(DeploymentPolicy.AllowPhoneCalls));
        }

        var state = (await read.Content.ReadFromJsonAsync<PhoneConnectionViewResponse>(Token))!;
        read.StatusCode.Should().Be(HttpStatusCode.OK);
        state.PhoneCallsAllowed.Should().BeFalse();
        state.Connections.Should().BeEmpty();
        scripted.Tests.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private static string Route(Guid spaceId) => $"/api/spaces/{spaceId}/phone-connections";

    private static string Key() => $"test-phone-key-{Guid.NewGuid():N}";

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    #endregion
}
