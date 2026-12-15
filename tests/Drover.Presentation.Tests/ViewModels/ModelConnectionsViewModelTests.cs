namespace Drover.Presentation.Tests.ViewModels;

/// <summary>The Add a connection form of the Models screen with the named providers the server offers.</summary>
public sealed class ModelConnectionsViewModelTests : IDisposable
{
    #region Private Fields

    private const string PresetsPath = "/api/model-provider-kinds";

    private static readonly string space = $"/api/spaces/{Samples.Session().Spaces[0].Id}";

    private static readonly string connectionsPath = $"{space}/model-connections";

    private static readonly Guid attemptId = Guid.NewGuid();

    private readonly FakeServer server = new();

    private readonly FakeModelSignInListener listener = new();

    private readonly SessionState session;

    #endregion

    #region Constructors

    public ModelConnectionsViewModelTests()
    {
        session = new(server.CreateApi(), new ShareInbox());
        server.Answer("GET", "/api/session", Samples.Session());
        server.Answer("GET", $"{space}/model-connections", Array.Empty<ModelConnectionSummary>());
    }

    #endregion

    #region Public Methods

    public void Dispose() => server.Dispose();

    [Fact]
    public async Task The_provider_choice_holds_the_servers_named_providers()
    {
        server.Answer("GET", PresetsPath, SampleProviders.Kinds(SampleProviders.All));
        var model = Models();

        await model.Open();

        model.Named.Options.Select(option => option.Label).Should().Equal(
            "Venice", "Sample hosted", "Sample keyless", "Sample optional", "Another compatible server");
    }

    [Fact]
    public async Task A_named_provider_hides_the_address_until_asked()
    {
        server.Answer("GET", PresetsPath, SampleProviders.Kinds(SampleProviders.All));
        var model = Models();
        await model.Open();
        model.StartAdding();

        model.ChooseProvider("sample-hosted");

        model.Kind.Should().Be("openai_compatible");
        model.BaseUrl.Should().Be("https://hosted.example.test/v1");
        model.Named.ShowsAddress.Should().BeFalse();
        model.Named.KeyLinkText.Should().Be("Get a key from Sample hosted");

        model.ChangeAddress();

        model.Named.ShowsAddress.Should().BeTrue();
        model.BaseUrl.Should().Be("https://hosted.example.test/v1");
    }

    [Fact]
    public async Task A_provider_with_no_key_shows_no_key_field()
    {
        server.Answer("GET", PresetsPath, SampleProviders.Kinds(SampleProviders.All));
        var model = Models();
        await model.Open();

        model.ChooseProvider("sample-keyless");

        model.Named.ShowsKey.Should().BeFalse();
        model.Named.ReachNote.Should().Be("DroverHand's server must be able to reach this address.");
    }

    [Fact]
    public async Task A_failed_read_of_the_list_draws_no_form_until_it_is_read_again()
    {
        server.Answer("GET", PresetsPath, HttpStatusCode.InternalServerError);
        var model = Models();

        await model.Open();

        model.Named.State.Should().Be(NamedProvidersState.Failed);
        model.Named.ShowsForm.Should().BeFalse();
        model.Connections.Should().NotBeNull("the connections load without the list");

        server.Answer("GET", PresetsPath, SampleProviders.Kinds(SampleProviders.All));
        await model.RetryProviders();

        model.Named.State.Should().Be(NamedProvidersState.Loaded);
    }

    [Fact]
    public async Task A_connection_of_a_kind_the_server_no_longer_offers_is_shown_with_its_notice()
    {
        var gone = new ModelConnectionSummary(
            Guid.NewGuid(), "Sample old", "sample-gone", null, true, "ready", null, [], null, null);
        server.Answer("GET", $"{space}/model-connections", new[] { gone });
        server.Answer("GET", PresetsPath, SampleProviders.Kinds());
        var model = Models();

        await model.Open();

        model.IsOff(gone).Should().BeTrue();
        model.StatusOf(gone).Should().Be((BadgeKind.Neutral, "Off"));
        model.OffWords(gone).Should().Be("The operator of this server switched sample-gone off.");
    }

    [Fact]
    public async Task A_server_that_offers_no_kind_draws_a_state_in_place_of_the_form()
    {
        server.Answer("GET", PresetsPath, Array.Empty<ModelProviderKindResponse>());
        var model = Models();

        await model.Open();
        model.StartAdding();
        await model.Add();

        model.Named.ShowsForm.Should().BeFalse();
        model.Named.ShowsState.Should().BeTrue();
        model.Named.StateTitle.Should().Be("This server offers no model provider");
        server.Sent("POST", $"{space}/model-connections").Should().BeEmpty();
    }

    [Fact]
    public async Task A_connection_of_an_offered_kind_is_not_off_and_nothing_is_said_while_the_list_is_unread()
    {
        var kept = new ModelConnectionSummary(
            Guid.NewGuid(), "Sample kept", "venice", null, true, "ready", null, [], null, null);
        server.Answer("GET", $"{space}/model-connections", new[] { kept });
        server.Answer("GET", PresetsPath, HttpStatusCode.InternalServerError);
        var model = Models();

        await model.Open();

        model.IsOff(kept).Should().BeFalse("the list could not be read, so nothing is known");
        server.Answer("GET", PresetsPath, SampleProviders.Kinds());
        await model.RetryProviders();
        model.IsOff(kept).Should().BeFalse();
        model.StatusOf(kept).Should().Be((BadgeKind.Ok, "Working"));
        model.Facts(kept).Should().Be("Venice key stored");
        model.Facts(kept with { HasKey = false }).Should().Be("No key stored for Venice");
    }

    [Fact]
    public async Task A_kind_the_client_has_never_heard_of_can_be_added()
    {
        var path = $"{space}/model-connections";
        var created = new ModelConnectionSummary(
            Guid.NewGuid(), "models.example.test", "sample-third", "https://models.example.test/v1", false, "pending", null, [], null, null);
        server.Answer("GET", PresetsPath, SampleProviders.KindsWithThird());
        server.Answer("POST", path, created, HttpStatusCode.Created);
        server.Answer("POST", $"{path}/{created.Id}/test", new ConnectionTestResponse(true, "Sample connected.", null, created));
        var model = Models();
        await model.Open();
        model.StartAdding();
        model.ChooseProvider("sample-third");
        model.BaseUrl = "https://models.example.test/v1";

        await model.Add();

        JsonSerializer.Deserialize<CreateModelConnectionRequest>(server.Sent("POST", path).Single(), JsonSerializerOptions.Web)!
            .Should().BeEquivalentTo(new CreateModelConnectionRequest(
                "sample-third", "models.example.test", "https://models.example.test/v1", null, null));
    }

    [Fact]
    public async Task A_required_field_left_empty_says_what_to_enter_and_adds_nothing()
    {
        server.Answer("GET", PresetsPath, SampleProviders.Kinds());
        var model = Models();
        await model.Open();
        model.StartAdding();

        await model.Add();

        model.AddKeyProblem.Should().Be("Enter the key.");
        server.Sent("POST", $"{space}/model-connections").Should().BeEmpty();
    }

    [Fact]
    public async Task A_connection_added_from_a_named_provider_is_compatible_and_takes_the_providers_name()
    {
        var path = $"{space}/model-connections";
        var created = new ModelConnectionSummary(
            Guid.NewGuid(), "Sample hosted", "openai_compatible", "https://hosted.example.test/v1", true, "pending", null, [], null, null);
        server.Answer("GET", PresetsPath, SampleProviders.Kinds(SampleProviders.All));
        server.Answer("POST", path, created, HttpStatusCode.Created);
        server.Answer("POST", $"{path}/{created.Id}/test", new ConnectionTestResponse(true, "Sample connected.", null, created));
        var model = Models();
        await model.Open();
        model.StartAdding();
        model.ChooseProvider("sample-hosted");
        model.ApiKey = "sample-key";

        await model.Add();

        JsonSerializer.Deserialize<CreateModelConnectionRequest>(server.Sent("POST", path).Single(), JsonSerializerOptions.Web)!
            .Should().BeEquivalentTo(new CreateModelConnectionRequest(
                "openai_compatible", "Sample hosted", "https://hosted.example.test/v1", "sample-key", null));
    }

    [Fact]
    public async Task A_connection_added_from_a_blank_provider_sends_the_built_address_and_a_bad_value_sends_nothing()
    {
        var path = $"{space}/model-connections";
        var created = new ModelConnectionSummary(
            Guid.NewGuid(), "Sample blank", "openai_compatible", "https://acct-1.blank.example.test/v1", true, "pending", null, [], null, null);
        server.Answer("GET", PresetsPath, SampleProviders.Kinds(SampleProviders.Blank));
        server.Answer("POST", path, created, HttpStatusCode.Created);
        server.Answer("POST", $"{path}/{created.Id}/test", new ConnectionTestResponse(true, "Sample connected.", null, created));
        var model = Models();
        await model.Open();
        model.StartAdding();
        model.ChooseProvider("sample-blank");
        model.ApiKey = "sample-key";

        model.Named.SetBlank("a/b");
        await model.Add();

        model.AddressProblem.Should().Be("Sample account is not valid.");
        server.Sent("POST", path).Should().BeEmpty();

        model.Named.SetBlank("acct-1");
        await model.Add();

        JsonSerializer.Deserialize<CreateModelConnectionRequest>(server.Sent("POST", path).Single(), JsonSerializerOptions.Web)!
            .Should().BeEquivalentTo(new CreateModelConnectionRequest(
                "openai_compatible", "Sample blank", "https://acct-1.blank.example.test/v1", "sample-key", null));
    }

    [Fact]
    public async Task A_connection_added_with_a_kind_of_its_own_wire_takes_its_name_its_hint_and_no_address()
    {
        var path = $"{space}/model-connections";
        var created = new ModelConnectionSummary(
            Guid.NewGuid(), "Sample own wire", "sample_own_wire", null, true, "pending", null, [], null, null);
        server.Answer("GET", PresetsPath, SampleProviders.WithOwnWire(SampleProviders.All));
        server.Answer("POST", path, created, HttpStatusCode.Created);
        server.Answer("POST", $"{path}/{created.Id}/test", new ConnectionTestResponse(true, "Sample connected.", null, created));
        var model = Models();
        await model.Open();
        model.StartAdding();
        model.ChooseProvider("sample_own_wire");
        model.BaseUrl = "https://ignored.example.test/v1";
        model.ApiKey = "sample-key";

        await model.Add();

        model.Named.KeyHint.Should().Be("Sample own wire hint.");
        model.Named.ShowsAddress.Should().BeFalse();
        JsonSerializer.Deserialize<CreateModelConnectionRequest>(server.Sent("POST", path).Single(), JsonSerializerOptions.Web)!
            .Should().BeEquivalentTo(new CreateModelConnectionRequest("sample_own_wire", "Sample own wire", null, "sample-key", null));
    }

    [Fact]
    public async Task Signing_in_again_reloads_the_open_catalog_saved_by_the_server()
    {
        var (signedOut, active) = SignInConnections();
        var modelsPath = $"{connectionsPath}/{signedOut.Id}/models";
        server.Answer("GET", PresetsPath, SignInProviders());
        server.AnswerInTurn("GET", connectionsPath, (ModelConnectionSummary[])[signedOut], [active]);
        server.AnswerInTurn("GET", modelsPath, (ModelCatalogResponse[])[CatalogEntry("old")], [CatalogEntry("new")]);
        AnswerSignIn(active);
        var model = Models();
        await model.Open();
        await model.ShowCatalog(signedOut);

        var running = model.SignInAgain(signedOut, _ => Task.CompletedTask);
        await Until(() => listener.Current is not null);
        listener.Current!.Bring("code=sample-code&state=sample");
        await running;

        model.Catalog!.Select(entry => entry.Model).Should().Equal("new");
        server.Sent("GET", modelsPath).Should().HaveCount(2, "sign-in reads the catalog saved by the server once");
        server.Sent("POST", $"{modelsPath}/refresh").Should().BeEmpty("sign-in already refreshed at the provider");
    }

    [Fact]
    public async Task Hiding_the_catalog_while_its_post_sign_in_read_waits_does_not_put_it_back()
    {
        var (signedOut, active) = SignInConnections();
        var modelsPath = $"{connectionsPath}/{signedOut.Id}/models";
        server.Answer("GET", PresetsPath, SignInProviders());
        server.AnswerInTurn("GET", connectionsPath, (ModelConnectionSummary[])[signedOut], [active]);
        server.Answer("GET", modelsPath, (ModelCatalogResponse[])[CatalogEntry("old")]);
        AnswerSignIn(active);
        var model = Models();
        await model.Open();
        await model.ShowCatalog(signedOut);
        var arrived = new TaskCompletionSource<CancellationToken>(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = server.Hold("GET", modelsPath, ignoreCancellation: true, arrived);

        var running = model.SignInAgain(signedOut, _ => Task.CompletedTask);
        await Until(() => listener.Current is not null);
        listener.Current!.Bring("code=sample-code&state=sample");
        await arrived.Task.WaitAsync(TimeSpan.FromSeconds(5), TestContext.Current.CancellationToken);
        model.HideCatalog();
        release.TrySetResult();
        await running;

        model.ShownCatalog.Should().BeNull();
        model.Catalog.Should().BeNull();
    }

    [Fact]
    public async Task A_manual_refresh_started_after_the_post_sign_in_read_keeps_its_newer_catalog()
    {
        var (signedOut, active) = SignInConnections();
        var modelsPath = $"{connectionsPath}/{signedOut.Id}/models";
        server.Answer("GET", PresetsPath, SignInProviders());
        server.AnswerInTurn("GET", connectionsPath, (ModelConnectionSummary[])[signedOut], [active]);
        server.Answer("GET", modelsPath, (ModelCatalogResponse[])[CatalogEntry("old")]);
        server.Answer(
            "POST",
            $"{modelsPath}/refresh",
            new ModelRefreshResponse(true, null, null, [CatalogEntry("manual-refresh")]));
        AnswerSignIn(active);
        var model = Models();
        await model.Open();
        await model.ShowCatalog(signedOut);
        var arrived = new TaskCompletionSource<CancellationToken>(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = server.Hold("GET", modelsPath, ignoreCancellation: true, arrived);

        var signingIn = model.SignInAgain(signedOut, _ => Task.CompletedTask);
        await Until(() => listener.Current is not null);
        listener.Current!.Bring("code=sample-code&state=sample");
        await arrived.Task.WaitAsync(TimeSpan.FromSeconds(5), TestContext.Current.CancellationToken);
        await model.RefreshCatalog(signedOut);
        release.TrySetResult();
        await signingIn;

        model.Catalog!.Select(entry => entry.Model).Should().Equal("manual-refresh");
        model.Notice.Should().Be("Model list refreshed.", "the older sign-in must not replace the newer operation's notice");
    }

    [Fact]
    public async Task A_manual_refresh_while_sign_in_reloads_connections_skips_the_older_catalog_read_and_notice()
    {
        var (signedOut, active) = SignInConnections();
        var modelsPath = $"{connectionsPath}/{signedOut.Id}/models";
        server.Answer("GET", PresetsPath, SignInProviders());
        server.AnswerInTurn("GET", connectionsPath, (ModelConnectionSummary[])[signedOut], [active]);
        server.Answer("GET", modelsPath, (ModelCatalogResponse[])[CatalogEntry("old")]);
        server.Answer(
            "POST",
            $"{modelsPath}/refresh",
            new ModelRefreshResponse(true, null, null, [CatalogEntry("manual-refresh")]));
        AnswerSignIn(active);
        var model = Models();
        await model.Open();
        await model.ShowCatalog(signedOut);
        var arrived = new TaskCompletionSource<CancellationToken>(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = server.Hold("GET", connectionsPath, ignoreCancellation: true, arrived);

        var signingIn = model.SignInAgain(signedOut, _ => Task.CompletedTask);
        await Until(() => listener.Current is not null);
        listener.Current!.Bring("code=sample-code&state=sample");
        await arrived.Task.WaitAsync(TimeSpan.FromSeconds(5), TestContext.Current.CancellationToken);
        await model.RefreshCatalog(signedOut);
        release.TrySetResult();
        await signingIn;

        model.Catalog!.Select(entry => entry.Model).Should().Equal("manual-refresh");
        model.Notice.Should().Be("Model list refreshed.", "the newer operation's notice stays current");
        server.Sent("GET", modelsPath).Should().ContainSingle("the stale sign-in skips its catalog read");
    }

    [Fact]
    public async Task A_catalog_read_that_fails_after_sign_in_clears_the_old_rows_and_marks_that_connection()
    {
        var (signedOut, active) = SignInConnections();
        var modelsPath = $"{connectionsPath}/{signedOut.Id}/models";
        server.Answer("GET", PresetsPath, SignInProviders());
        server.AnswerInTurn("GET", connectionsPath, (ModelConnectionSummary[])[signedOut], [active]);
        server.Answer("GET", modelsPath, (ModelCatalogResponse[])[CatalogEntry("old")]);
        AnswerSignIn(active);
        var model = Models();
        await model.Open();
        await model.ShowCatalog(signedOut);
        server.Answer("GET", modelsPath, HttpStatusCode.InternalServerError);

        var running = model.SignInAgain(signedOut, _ => Task.CompletedTask);
        await Until(() => listener.Current is not null);
        listener.Current!.Bring("code=sample-code&state=sample");
        await running;

        model.Catalog.Should().BeNull();
        model.Problems.Should().ContainKey(signedOut.Id);
        model.SignIn.Stage.Should().Be(ModelSignInStage.Done, "catalog display failure does not undo the successful sign-in");
    }

    [Fact]
    public async Task A_failed_manual_refresh_marks_the_connection_and_says_that_saved_rows_are_still_shown()
    {
        var (_, active) = SignInConnections();
        var modelsPath = $"{connectionsPath}/{active.Id}/models";
        server.Answer("GET", PresetsPath, SignInProviders());
        server.Answer("GET", connectionsPath, (ModelConnectionSummary[])[active]);
        server.Answer("GET", modelsPath, (ModelCatalogResponse[])[CatalogEntry("saved")]);
        server.Answer(
            "POST",
            $"{modelsPath}/refresh",
            new ModelRefreshResponse(false, "The provider could not be reached.", "unreachable", [CatalogEntry("saved")]));
        var model = Models();
        await model.Open();
        await model.ShowCatalog(active);

        await model.RefreshCatalog(active);

        model.Notice.Should().Be("The provider could not be reached.");
        model.NoticeIsProblem.Should().BeTrue();
        model.Problems[active.Id].Should().Be("The provider could not be reached. The saved model list is still shown.");
        model.Catalog!.Select(entry => entry.Model).Should().Equal("saved");
    }

    [Fact]
    public async Task Removing_a_connection_in_use_says_how_many_bots_use_it()
    {
        const string Problem = "2 bots use this connection. Choose another model for them first.";
        var (_, active) = SignInConnections();
        server.Answer("GET", PresetsPath, SignInProviders());
        server.Answer("GET", connectionsPath, (ModelConnectionSummary[])[active]);
        server.Refuse("DELETE", $"{connectionsPath}/{active.Id}", HttpStatusCode.Conflict, Problem);
        var model = Models();
        await model.Open();

        await model.Remove(active);

        model.Problems[active.Id].Should().Be(Problem);
        model.Connections.Should().ContainSingle().Which.Id.Should().Be(active.Id);
    }

    [Fact]
    public async Task Removing_a_plan_closes_its_catalog_and_removes_only_that_card()
    {
        var (_, active) = SignInConnections();
        var other = active with { Id = Guid.NewGuid() };
        server.Answer("GET", PresetsPath, SignInProviders());
        server.Answer("GET", connectionsPath, (ModelConnectionSummary[])[other, active]);
        server.Answer("GET", $"{connectionsPath}/{active.Id}/models", (ModelCatalogResponse[])[CatalogEntry("old")]);
        server.Answer("DELETE", $"{connectionsPath}/{active.Id}", HttpStatusCode.NoContent);
        var model = Models();
        await model.Open();
        await model.ShowCatalog(active);

        await model.Remove(active);

        model.ShownCatalog.Should().BeNull();
        model.Catalog.Should().BeNull();
        model.Connections.Should().ContainSingle().Which.Should().BeEquivalentTo(other);
    }

    [Fact]
    public async Task Signing_out_closes_that_connections_open_catalog()
    {
        var (_, active) = SignInConnections();
        var modelsPath = $"{connectionsPath}/{active.Id}/models";
        server.Answer("GET", PresetsPath, SignInProviders());
        server.Answer("GET", connectionsPath, (ModelConnectionSummary[])[active]);
        server.Answer("GET", modelsPath, (ModelCatalogResponse[])[CatalogEntry("old")]);
        server.Answer("DELETE", $"{connectionsPath}/{active.Id}/sign-in", HttpStatusCode.NoContent);
        var model = Models();
        await model.Open();
        await model.ShowCatalog(active);
        server.Answer("GET", connectionsPath, HttpStatusCode.InternalServerError);

        await model.SignOut(active);

        model.ShownCatalog.Should().BeNull();
        model.Catalog.Should().BeNull();
        model.Problems.Should().ContainKey(active.Id, "the connection reload failed after sign-out succeeded");
    }

    #endregion

    #region Private Methods

    private void AnswerSignIn(ModelConnectionSummary connection)
    {
        server.Answer("POST", $"{connectionsPath}/sign-in", new ModelSignInStarted(
            attemptId,
            "https://auth.example.test/authorize?state=sample",
            ModelSignInWaits.Return));
        server.Answer("POST", $"{connectionsPath}/sign-in/{attemptId}/finish", connection);
    }

    private static ModelCatalogResponse CatalogEntry(string id) =>
        new(
            id,
            id,
            new ModelCapabilitiesResponse(null, null, true, true, false, false, [], false, false),
            new ModelPriceResponse(null, null, null, "USD"),
            null,
            [],
            "available",
            DateTimeOffset.UnixEpoch);

    private static (ModelConnectionSummary SignedOut, ModelConnectionSummary Active) SignInConnections()
    {
        var signedOut = new ModelConnectionSummary(
            Guid.NewGuid(),
            "Sample plan",
            "sample_plan_signin",
            null,
            false,
            "ready",
            null,
            [],
            null,
            null,
            new ModelSignInSummary(ModelSignInStatuses.SignedOut, null));
        return (signedOut, signedOut with { SignIn = new(ModelSignInStatuses.Active, "sam@example.test") });
    }

    private static ModelProviderKindResponse[] SignInProviders() =>
    [
        .. SampleProviders.WithOwnWire(),
        new(
            "sample_plan_signin",
            "Sample plan",
            "required",
            "fixed",
            null,
            null,
            false,
            [],
            SignIn: true,
            SignInName: "Sample",
            PersonalPlan: true,
            ChecksCatalogOnly: true),
    ];

    private static async Task Until(Func<bool> condition)
    {
        for (var tries = 0; tries < 200 && !condition(); tries++)
        {
            await Task.Delay(10, TestContext.Current.CancellationToken);
        }

        condition().Should().BeTrue();
    }

    private ModelConnectionsViewModel Models() =>
        new(server.CreateApi(), session, new(server.CreateApi(), session, NullLogger<SpaceVoice>.Instance), listener, NullLogger<ModelConnectionsViewModel>.Instance);

    #endregion
}
