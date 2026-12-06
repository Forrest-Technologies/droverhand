namespace Drover.Server.Tests;

/// <summary>
/// A server whose deployment policy keeps every tool set to Ask asking, as the hosted preset does: neither a space nor a
/// bot can choose a looser level, and the page is told which levels it may offer.
/// </summary>
public sealed class ApprovalFloorApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>
    {
        ["Drover:SignInRateLimit:PermitLimit"] = "1000",
        [$"Drover:Policy:Rules:{nameof(DeploymentPolicy.LoosestApprovalLevel)}"] = nameof(ApprovalLevel.AskBeforeWrites),
    };

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));

    #endregion

    #region Public Methods

    [Fact]
    public async Task Neither_a_space_nor_a_bot_can_ask_less_than_the_server_allows()
    {
        var owner = await SeedPerson("owner");
        var client = NewClient();
        (await client.SignIn(owner.Email, owner.Password)).EnsureSuccessStatusCode();
        var space = $"/api/spaces/{owner.SpaceId}";
        var connection = await ReadAs<ModelConnectionSummary>(
            await client.Post($"{space}/model-connections", new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted")),
            HttpStatusCode.Created);
        var bot = await ReadAs<BotSummary>(
            await client.Post($"{space}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null)),
            HttpStatusCode.Created);

        var offered = await ReadAs<SpaceApprovalsResponse>(await client.Get($"{space}/approvals"), HttpStatusCode.OK);
        var spaceNever = await client.Put($"{space}/approvals", new SetSpaceApprovalsRequest("never", false));
        var botNever = await client.Put(
            $"{space}/bots/{bot.Id}/definition",
            new UpdateBotRequest(null, null, null, null, null, null, null, null, null, null, null, null, null) { ApprovalLevel = "never" });

        offered.Available.Should().Equal("writes");
        spaceNever.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(spaceNever)).Should().Be(ApprovalLevelService.LooserThanServer(ApprovalLevel.AskBeforeWrites));
        botNever.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(botNever)).Should().Be(ApprovalLevelService.LooserThanServer(ApprovalLevel.AskBeforeWrites));
    }

    #endregion

    #region Private Methods

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private static async Task<T> ReadAs<T>(HttpResponseMessage response, HttpStatusCode expected)
    {
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
