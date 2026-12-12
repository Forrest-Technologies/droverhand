namespace Drover.Server.Tests;

/// <summary>
/// Who may answer the card of a bot's first use of a person's screen, through the HTTP API over real PostgreSQL:
/// only the person the run is for. What the card asks and covers is <c>LocalScreenApprovalTests</c>' in the engine's
/// tests.
/// </summary>
public sealed class ConnectorScreenApprovalApiTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task Only_the_owner_can_request_a_recent_picture_and_clients_must_not_cache_it()
    {
        var owner = await SeedPerson("preview-owner");
        var other = await SeedMember(owner.SpaceId, "preview-admin", MembershipRole.Admin);
        var caller = await SignIn(owner.Email, owner.Password);
        var admin = await SignIn(other.Email, other.Password);
        var tenant = Services.GetRequiredService<RunScopes>().For(owner.SpaceId, owner.UserId);
        var id = Guid.NewGuid();
        var bytes = "sample picture"u8.ToArray();
        Services.GetRequiredService<ScreenPreviews>().Keep(tenant, id, bytes).Should().BeTrue();
        var path = $"/api/spaces/{owner.SpaceId}/connectors/screens/{id}";

        using var denied = await admin.Get(path);
        denied.StatusCode.Should().Be(HttpStatusCode.NotFound);
        using var received = await caller.Get(path);
        received.StatusCode.Should().Be(HttpStatusCode.OK);
        received.Headers.CacheControl?.NoStore.Should().BeTrue();
        received.Content.Headers.ContentType?.MediaType.Should().Be("image/png");
        (await received.Content.ReadAsByteArrayAsync(Token)).Should().Equal(bytes);
    }

    [Theory]
    [InlineData(MembershipRole.Admin)]
    [InlineData(MembershipRole.Member)]
    public async Task Anyone_but_the_runs_own_person_gets_403_for_a_screen_card(MembershipRole role)
    {
        var owner = await SeedPerson("screen-card-owner");
        var other = await SeedMember(owner.SpaceId, "screen-card-other", role);
        var asOther = await SignIn(other.Email, other.Password);
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId, RunTrigger.Message, rootShared: true, delegateToChild: false);
        await HoldForItsPerson(call, "local_windows");
        var route = $"/api/spaces/{owner.SpaceId}/tool-calls/{call.ToolCallId}/decision";

        using var allowed = await asOther.Post(route, new ToolDecisionRequest(true));
        using var denied = await asOther.Post(route, new ToolDecisionRequest(false));

        allowed.StatusCode.Should().Be(HttpStatusCode.Forbidden, "only the person whose screen it is may allow it");
        denied.StatusCode.Should().Be(HttpStatusCode.Forbidden, "and only they may refuse it");
        (await ReadText("SELECT status FROM tool_calls WHERE id = @id", call.ToolCallId)).Should().Be("pending_approval");
        (await ReadText("SELECT count(*)::text FROM connector_thread_approvals WHERE space_id = @id", owner.SpaceId)).Should().Be("0");
    }

    #endregion

    #region Private Methods

    /// <summary>Leaves the seeded call as the engine leaves a screen call that waits for its person, in a shared conversation.</summary>
    private async Task HoldForItsPerson(BuiltinToolCall call, string toolName)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(
            """
            UPDATE tool_calls SET tool_name = @tool, status = 'pending_approval' WHERE id = @call;
            UPDATE runs SET status = 'waiting' WHERE id = @run;
            """,
            connection);
        command.Parameters.AddWithValue("tool", toolName);
        command.Parameters.AddWithValue("call", call.ToolCallId);
        command.Parameters.AddWithValue("run", call.RunId);
        (await command.ExecuteNonQueryAsync(Token)).Should().Be(1 + 1);
    }

    private async Task<string?> ReadText(string sql, Guid id)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(sql, connection);
        command.Parameters.AddWithValue("id", id);
        return await command.ExecuteScalarAsync(Token) as string;
    }

    #endregion
}
