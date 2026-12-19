namespace Drover.Server.Tests;

/// <summary>Expo registration stays off until the operator opts in. Web Push is unchanged.</summary>
public sealed class ExpoPushOffApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task Expo_registration_is_missing_until_the_operator_opts_in()
    {
        var alice = await SignIn(await SeedPerson("alice"));
        var installation = Guid.CreateVersion7();

        (await alice.Put("/api/push/expo", new ExpoPushDeviceRequest("ExponentPushToken[sample-off]", installation)))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await alice.Delete($"/api/push/expo/{installation}")).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await NewClient().Put("/api/push/expo", new ExpoPushDeviceRequest("ExponentPushToken[sample-off]", installation)))
            .StatusCode.Should().BeOneOf(HttpStatusCode.Unauthorized, HttpStatusCode.BadRequest);
    }

    #endregion

    #region Private Methods

    private async Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person)
    {
        var client = NewClient();
        (await client.SignIn(person.Email, person.Password)).EnsureSuccessStatusCode();
        return client;
    }

    #endregion
}


/// <summary>Authenticated Expo registration bound to the current person, with no token in a response or a log.</summary>
public sealed class ExpoPushApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly FakeExpoPushChannel channel = new();

    #endregion

    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        [$"Drover:Policy:Rules:{nameof(DeploymentPolicy.AllowExpoPush)}"] = "true",
    };

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.RemoveAll<IExpoPushChannel>();
        services.AddSingleton<IExpoPushChannel>(channel);
    }

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_person_registers_and_revokes_only_their_own_installation()
    {
        var alicePerson = await SeedPerson("alice");
        var bobPerson = await SeedPerson("bob");
        var alice = await SignIn(alicePerson);
        var bob = await SignIn(bobPerson);
        var installation = Guid.CreateVersion7();
        var token = "ExponentPushToken[sample-alice-1]";

        (await NewClient().Put("/api/push/expo", new ExpoPushDeviceRequest(token, installation))).StatusCode
            .Should().BeOneOf(HttpStatusCode.Unauthorized, HttpStatusCode.BadRequest);
        (await alice.Put("/api/push/expo", new ExpoPushDeviceRequest(token, installation))).StatusCode
            .Should().Be(HttpStatusCode.NoContent);
        (await bob.Delete($"/api/push/expo/{installation}")).StatusCode.Should().Be(HttpStatusCode.NoContent);

        (await CountRegistrations(alicePerson.UserId, installation)).Should().Be(1, "bob cannot revoke alice's installation");
        Logs.AllText().Should().NotContain(token);

        (await alice.Delete($"/api/push/expo/{installation}")).StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await CountRegistrations(alicePerson.UserId, installation)).Should().Be(0);
    }

    [Fact]
    public async Task A_token_moves_to_the_person_who_registers_it_and_never_wakes_the_previous_account()
    {
        var alicePerson = await SeedPerson("alice");
        var bobPerson = await SeedPerson("bob");
        var alice = await SignIn(alicePerson);
        var bob = await SignIn(bobPerson);
        var token = "ExponentPushToken[sample-shared-1]";

        (await alice.Put("/api/push/expo", new ExpoPushDeviceRequest(token, Guid.CreateVersion7()))).EnsureSuccessStatusCode();
        (await bob.Put("/api/push/expo", new ExpoPushDeviceRequest(token, Guid.CreateVersion7()))).EnsureSuccessStatusCode();

        (await CountRegistrations(alicePerson.UserId)).Should().Be(0);
        (await CountRegistrations(bobPerson.UserId)).Should().Be(1);
    }

    [Fact]
    public async Task A_malformed_token_or_empty_installation_is_refused()
    {
        var alice = await SignIn(await SeedPerson("alice"));

        (await alice.Put("/api/push/expo", new ExpoPushDeviceRequest("not-a-token", Guid.CreateVersion7()))).StatusCode
            .Should().Be(HttpStatusCode.BadRequest);
        (await alice.Put("/api/push/expo", new ExpoPushDeviceRequest("ExponentPushToken[sample-ok]", Guid.Empty))).StatusCode
            .Should().Be(HttpStatusCode.BadRequest);
        (await alice.Put("/api/push/expo", new ExpoPushDeviceRequest($"ExponentPushToken[{new string('a', 300)}]", Guid.CreateVersion7())))
            .StatusCode.Should().Be(HttpStatusCode.BadRequest);
    }

    #endregion

    #region Private Methods

    private async Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person)
    {
        var client = NewClient();
        (await client.SignIn(person.Email, person.Password)).EnsureSuccessStatusCode();
        return client;
    }

    private async Task<int> CountRegistrations(Guid userId, Guid? installationId = null)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = connection.CreateCommand();
        command.CommandText = installationId is { } installation
            ? "SELECT count(*) FROM expo_push_registrations WHERE user_id = @user AND installation_id = @installation"
            : "SELECT count(*) FROM expo_push_registrations WHERE user_id = @user";
        command.Parameters.AddWithValue("user", userId);
        if (installationId is { } id)
        {
            command.Parameters.AddWithValue("installation", id);
        }

        return Convert.ToInt32(await command.ExecuteScalarAsync(Token), CultureInfo.InvariantCulture);
    }

    #endregion

    #region Nested Types

    private sealed class FakeExpoPushChannel : IExpoPushChannel
    {
        #region Properties

        public string Kind => "expo-fake";

        #endregion

        #region Interface Implementations

        public Task<ExpoPushSendResult> Send(string token, CancellationToken cancellationToken) =>
            Task.FromResult(new ExpoPushSendResult(PushOutcome.Delivered, "ticket-fake"));

        public Task<IReadOnlyList<ExpoPushReceipt>> ReadReceipts(
            IReadOnlyList<string> ticketIds,
            CancellationToken cancellationToken) =>
            Task.FromResult<IReadOnlyList<ExpoPushReceipt>>([]);

        #endregion
    }

    #endregion
}
