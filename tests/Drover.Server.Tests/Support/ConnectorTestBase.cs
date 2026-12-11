namespace Drover.Server.Tests.Support;

/// <summary>
/// Shared helpers for connector server tests: signing in, creating pairing codes, exchanging them through
/// <c>POST /api/connector/pair</c>, and sending authenticated connector requests without antiforgery tokens.
/// </summary>
public abstract class ConnectorTestBase(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Protected Methods

    protected async Task<ApiClient> SignIn(string email, string password, string? remoteIp = null)
    {
        var client = NewClient(remoteIp);
        var response = await client.SignIn(email, password);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        return client;
    }

    protected async Task<ConnectorPairingResponse> CreatePairingCode(ApiClient member, Guid spaceId)
    {
        using var response = await member.Post($"/api/spaces/{spaceId}/connectors/pairing");
        response.StatusCode.Should().Be(HttpStatusCode.Created);
        return (await response.Content.ReadFromJsonAsync<ConnectorPairingResponse>(Token))!;
    }

    protected async Task<PairedSession> PairConnector(
        ApiClient member,
        Guid spaceId,
        string name = "Sam's laptop",
        string platform = "macos",
        string? version = "1.0.0")
    {
        var pairing = await CreatePairingCode(member, spaceId);
        return await PairWithCode(pairing.Code, name, platform, version);
    }

    protected async Task<PairedSession> PairWithCode(
        string code,
        string name = "Sam's laptop",
        string platform = "macos",
        string? version = "1.0.0")
    {
        using var response = await NewOutsideClient().PostAsJsonAsync(
            "/api/connector/pair",
            new PairConnectorRequest(code, name, platform, version),
            Token);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        var session = (await response.Content.ReadFromJsonAsync<PairedSession>(Token))!;
        return session with { Code = code };
    }

    /// <summary>A bot of the space, made in the database, with a model connection of its own.</summary>
    protected async Task<Guid> SeedBot(Guid spaceId, Guid userId, string name)
    {
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        var db = provider.GetRequiredService<DroverDbContext>();
        var connection = new ModelConnection { SpaceId = spaceId, Name = $"{name} model", Kind = "scripted", Status = ConnectionStatus.Ready };
        var bot = new Bot
        {
            Name = name,
            Handle = $"{name.ToLowerInvariant()}-{Guid.CreateVersion7():N}"[..24],
            ModelConnectionId = connection.Id,
            Model = "scripted",
        };
        db.ModelConnections.Add(connection);
        db.Bots.Add(bot);
        db.BotAncestors.Add(new BotAncestor { AncestorBotId = bot.Id, DescendantBotId = bot.Id, Distance = 0 });
        await db.SaveChangesAsync(Token);
        await work.Commit(Token);
        return bot.Id;
    }

    protected HttpClient NewConnectorClient(string accessToken)
    {
        var client = NewOutsideClient();
        client.DefaultRequestHeaders.Authorization = new("Bearer", accessToken);
        return client;
    }

    protected Task<HttpResponseMessage> SendState(
        string accessToken,
        ConnectorStateRequest state)
    {
        var client = NewConnectorClient(accessToken);
        return client.PutAsJsonAsync("/api/connector/state", state, Token);
    }

    protected Task<HttpResponseMessage> SendRefresh(string refreshToken) =>
        NewOutsideClient().PostAsJsonAsync("/api/connector/refresh", new { refreshToken }, Token);

    protected async Task<BearerTokens> ReadTokens(HttpResponseMessage response)
    {
        using (response)
        {
            response.EnsureSuccessStatusCode();
            return (await response.Content.ReadFromJsonAsync<BearerTokens>(Token))!;
        }
    }

    protected Task<BuiltinToolCall> SeedConnectorCall(Guid spaceId, Guid userId) =>
        SeedConnectorCall(spaceId, userId, RunTrigger.Message, rootShared: false, delegateToChild: false);

    protected async Task<BuiltinToolCall> SeedConnectorCall(
        Guid spaceId,
        Guid userId,
        RunTrigger rootTrigger,
        bool rootShared,
        bool delegateToChild = true)
    {
        Guid botId;
        Guid runId;
        Guid threadId;
        Guid toolCallId;
        var now = Services.GetRequiredService<TimeProvider>().GetUtcNow();

        await using (var scope = Services.CreateAsyncScope())
        {
            var provider = scope.ServiceProvider;
            provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
            await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
            var db = provider.GetRequiredService<DroverDbContext>();

            var bot = await db.Bots.AsNoTracking().FirstOrDefaultAsync(Token);

            if (bot is null)
            {
                var connection = await db.ModelConnections.AsNoTracking().FirstOrDefaultAsync(Token);

                if (connection is null)
                {
                    connection = new ModelConnection
                    {
                        Name = "Test Model",
                        Kind = "scripted",
                        DefaultModel = "scripted",
                        Status = ConnectionStatus.Ready,
                    };
                    db.ModelConnections.Add(connection);
                }

                bot = new Bot
                {
                    Name = "Test Bot",
                    Handle = $"bot-{Guid.CreateVersion7():N}"[..24],
                    ModelConnectionId = connection.Id,
                    Model = "scripted",
                };
                db.Bots.Add(bot);
            }

            botId = bot.Id;

            var tool = await db.Tools.AsNoTracking().FirstOrDefaultAsync(Token);

            if (tool is null)
            {
                tool = new Tool
                {
                    Name = "local.run",
                    Title = "Run command",
                    Description = "Run a command.",
                    InputSchema = JsonElement.Parse("{}"),
                    DefinitionHash = "test-hash",
                    Sensitivity = ToolSensitivity.Write,
                    FirstSeenAt = now,
                    LastSeenAt = now,
                };
                db.Tools.Add(tool);
            }

            var rootThread = new ChatThread
            {
                AudienceUserId = rootShared ? Audience.Everyone : userId,
                OwnerUserId = userId,
                BotId = botId,
                Title = "Root conversation",
            };
            db.Threads.Add(rootThread);

            var rootRunId = Guid.CreateVersion7();
            db.Runs.Add(new Run
            {
                Id = rootRunId,
                ThreadId = rootThread.Id,
                BotId = botId,
                PrincipalUserId = userId,
                Trigger = rootTrigger,
                RootRunId = rootRunId,
                Status = RunStatus.Running,
            });

            if (delegateToChild)
            {
                var childThread = new ChatThread
                {
                    AudienceUserId = userId,
                    OwnerUserId = userId,
                    BotId = botId,
                    Title = "Delegated thread",
                };
                db.Threads.Add(childThread);

                runId = Guid.CreateVersion7();
                threadId = childThread.Id;
                db.Runs.Add(new Run
                {
                    Id = runId,
                    ThreadId = childThread.Id,
                    BotId = botId,
                    PrincipalUserId = userId,
                    Trigger = RunTrigger.Delegation,
                    ParentRunId = rootRunId,
                    RootRunId = rootRunId,
                    Depth = 1,
                    Status = RunStatus.Running,
                });
            }
            else
            {
                runId = rootRunId;
                threadId = rootThread.Id;
            }

            toolCallId = Guid.CreateVersion7();
            db.ToolCalls.Add(new ToolCall
            {
                Id = toolCallId,
                AudienceUserId = delegateToChild || !rootShared ? userId : Audience.Everyone,
                RunId = runId,
                ThreadId = threadId,
                ToolId = tool.Id,
                ToolName = tool.Name,
                Arguments = JsonElement.Parse("{}"),
                Status = ToolCallStatus.Running,
                StartedAt = now,
            });

            await work.Commit(Token);
        }

        return new BuiltinToolCall(
            JsonElement.Parse("{}"),
            botId,
            runId,
            toolCallId,
            Services.GetRequiredService<RunScopes>().For(spaceId, userId),
            _ => Task.CompletedTask,
            () => Task.CompletedTask,
            _ => { })
        {
            ThreadId = threadId,
            AudienceUserId = userId,
            IsDelegated = delegateToChild,
        };
    }

    #endregion

    #region Nested Types

    protected sealed record BearerTokens(string AccessToken, string RefreshToken)
    {
        public override string ToString() => nameof(BearerTokens);
    }

    protected sealed record PairedSession(
        string AccessToken,
        string RefreshToken,
        Guid ConnectorId,
        string ConnectorName,
        string AccountName,
        string SpaceName)
    {
        public string Code { get; init; } = string.Empty;

        public override string ToString() => nameof(PairedSession);
    }

    #endregion
}
