namespace Drover.Server.Tests;

/// <summary>
/// The connector program's own library (<c>Drover.Connector</c>) against the real in-process server and PostgreSQL:
/// it pairs with a real code, sends its state, and does real jobs the broker hands it in a temporary folder, so the
/// two ends are checked against each other rather than against a copy of the contract.
/// </summary>
public sealed class ConnectorProgramTests(PostgresServer postgres) : ConnectorTestBase(postgres), IDisposable
{
    #region Private Fields

    private readonly string folder = Directory.CreateTempSubdirectory("drover-connector-site-").FullName;

    private readonly string config = Directory.CreateTempSubdirectory("drover-connector-config-").FullName;

    #endregion

    #region Public Methods

    public void Dispose()
    {
        Directory.Delete(folder, recursive: true);
        Directory.Delete(config, recursive: true);
    }

    #endregion

    #region Tests

    [Fact]
    public async Task The_connector_pairs_reports_its_folder_and_does_jobs_from_the_broker()
    {
        var owner = await SeedPerson("connector-program-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var pairing = await CreatePairingCode(member, owner.SpaceId);
        var tokens = new Drover.Connector.FileTokenStore(Path.Combine(config, "credential.json"));
        using var http = NewOutsideClient();
        var paired = await Drover.Connector.ConnectorApi.Pair(http, tokens, pairing.Code, "Sample laptop", "1.0.0", Token);
        var guard = new Drover.Connector.FolderGuard([new ConnectorFolderItem("site", folder)], config);
        using var api = new Drover.Connector.ConnectorApi(http, tokens, TimeProvider.System);
        using var loop = new Drover.Connector.ConnectorLoop(
            api,
            new Drover.Connector.ConnectorSettings([], [], "1.0.0"),
            guard,
            tokens,
            NullLogger.Instance);
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
        var running = loop.Run(stop.Token);
        await File.WriteAllTextAsync(Path.Combine(folder, "notes.txt"), "sample notes", Token);

        await WaitForState(member, owner.SpaceId);
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var read = await broker.RunJob(
            await SeedConnectorCall(owner.SpaceId, owner.UserId),
            paired.ConnectorId,
            ConnectorJobKind.ReadFile,
            JsonSerializer.SerializeToElement(new LocalPathJob("notes.txt")),
            Token).WaitAsync(TimeSpan.FromSeconds(30), Token);
        var outside = await broker.RunJob(
            await SeedConnectorCall(owner.SpaceId, owner.UserId),
            paired.ConnectorId,
            ConnectorJobKind.ReadFile,
            JsonSerializer.SerializeToElement(new LocalPathJob("../")),
            Token).WaitAsync(TimeSpan.FromSeconds(30), Token);

        read.IsError.Should().BeFalse();
        read.Result.Deserialize<LocalReadFileResult>()!.Content.Should().Be("sample notes");
        outside.IsError.Should().BeTrue();
        outside.Result.GetProperty("error").GetString().Should().Be(Drover.Connector.FolderGuard.OutsideSentence);

        await stop.CancelAsync();
        await running.WaitAsync(TimeSpan.FromSeconds(30), Token);
    }

    [Fact]
    public async Task Removing_the_computer_ends_the_connector_with_the_removed_sentence()
    {
        var owner = await SeedPerson("connector-program-removed");
        var member = await SignIn(owner.Email, owner.Password);
        var pairing = await CreatePairingCode(member, owner.SpaceId);
        var tokens = new Drover.Connector.FileTokenStore(Path.Combine(config, "credential.json"));
        using var http = NewOutsideClient();
        var paired = await Drover.Connector.ConnectorApi.Pair(http, tokens, pairing.Code, "Sample laptop", null, Token);
        using var api = new Drover.Connector.ConnectorApi(http, tokens, TimeProvider.System);
        using var loop = new Drover.Connector.ConnectorLoop(
            api,
            new Drover.Connector.ConnectorSettings([], [], null),
            new Drover.Connector.FolderGuard([new ConnectorFolderItem("site", folder)], config),
            tokens,
            NullLogger.Instance);
        var running = loop.Run(Token);
        await WaitForState(member, owner.SpaceId);

        using (var removed = await member.Delete($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}"))
        {
            removed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var ending = () => running.WaitAsync(TimeSpan.FromSeconds(30), Token);
        (await ending.Should().ThrowAsync<Drover.Connector.ConnectorRemovedException>())
            .WithMessage("This computer was removed in Drover.");
        File.Exists(tokens.Path).Should().BeFalse();
    }

    #endregion

    #region Private Methods

    private async Task WaitForState(ApiClient member, Guid spaceId)
    {
        var until = DateTime.UtcNow.AddSeconds(30);

        while (true)
        {
            using var response = await member.Get($"/api/spaces/{spaceId}/connectors");
            var listed = (await response.Content.ReadFromJsonAsync<List<ConnectorSummary>>(Token))!;

            if (listed is [{ Folders: [{ Name: "site" }], Connected: true }])
            {
                return;
            }

            DateTime.UtcNow.Should().BeBefore(until, "the connector should report its folder");
            await Task.Delay(50, Token);
        }
    }

    #endregion
}
