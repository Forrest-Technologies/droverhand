namespace Drover.Server.Tests;

/// <summary>
/// Signing in to a tool server, end to end: the real adapter and protocol library, a real tool server with its own
/// sign-in on loopback, the real callback, vault, worker, and API. The test plays the person's browser.
/// </summary>
public sealed class ToolSignInApiTests(PostgresServer postgres) : ToolServerTestBase(postgres)
{
    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        ["Drover:PublicUrl"] = "https://drover.example.test",
    };

    #endregion

    #region Tests

    [Theory]
    [InlineData(ServerGeneration.Stateless)]
    [InlineData(ServerGeneration.SessionBased)]
    public async Task A_person_signs_in_and_a_bot_acts_with_their_tokens_and_nobody_elses_and_no_token_is_shown(ServerGeneration generation)
    {
        Script = new ScriptedModel(
            [new ToolCallOutput("c1", "calendar__echo", """{"text":"mine"}""")],
            [new TextOutput("Done.")],
            [new ToolCallOutput("c2", "calendar__echo", """{"text":"not mine"}""")],
            [new TextOutput("I could not.")]);
        await using var server = await SdkToolServer.Start(new ToolServerSpec(generation) { SignIn = new ToolServerSignIn() });
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var admin = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";

        var createdBody = await (await admin.Post($"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", server.Url.ToString(), "oauth"))).Content.ReadAsStringAsync(Token);
        var created = JsonSerializer.Deserialize<ToolConnectionRefresh>(createdBody, JsonSerializerOptions.Web)!;
        var id = created.Connection.Id;
        var startBody = await (await asMember.Post($"{space}/tool-connections/{id}/sign-in")).Content.ReadAsStringAsync(Token);
        var start = JsonSerializer.Deserialize<ToolSignInStart>(startBody, JsonSerializerOptions.Web)!;
        var back = await ComeBack(asMember, await server.Approve(new Uri(start.AuthorizationUrl!)));
        var forMemberBody = await (await asMember.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token);
        var forAdminBody = await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token);
        var toolsBody = await (await admin.Get($"{space}/tool-connections/{id}/tools")).Content.ReadAsStringAsync(Token);

        created.Connection.Should().Match<ToolConnectionSummary>(connection =>
            connection.AuthKind == "oauth" && connection.SignInScope == "per_user" && connection.SignIn == "needs_sign_in" && connection.Status == "pending");
        created.Problem.Should().Contain("Sign in");
        start.Step.Should().Be("redirect", start.Problem);
        back.Should().StartWith("/?tool-sign-in=connected");
        Summary(forMemberBody, id).Should().Match<ToolConnectionSummary>(connection => connection.SignIn == "signed_in" && connection.Status == "ready");
        Summary(forAdminBody, id).SignIn.Should().Be("needs_sign_in", "one person's sign-in is nobody else's");
        toolsBody.Should().Contain("calendar__echo", "the first sign-in lists the server's tools into the space's catalog");

        var bot = await CreateBot(admin, alice.SpaceId);
        await Grant(alice.SpaceId, alice.UserId, bot.Id, "echo");
        var callsBefore = server.Requests;
        var mine = await Ask(asMember, alice.SpaceId, bot.Id, "Use my calendar");
        var callsForMember = server.Requests - callsBefore;
        var notMine = await Ask(admin, alice.SpaceId, bot.Id, "Use my calendar");
        var events = await (await asMember.Get($"{space}/runs/{mine.Id}/events")).Content.ReadAsStringAsync(Token);

        mine.Status.Should().Be("completed", mine.Error?.Message);
        Script.Requests[1].Should().Contain(new SeenMessage("tool", "c1 = \"echo: mine\""));
        callsForMember.Should().BeGreaterThan(0);
        notMine.Status.Should().Be("completed", notMine.Error?.Message);
        Script.Requests[3].Should().Contain(message => message.Role == "tool" && message.Summary.Contains("needs you to sign in", StringComparison.Ordinal));
        server.Requests.Should().Be(callsBefore + callsForMember, "a run for a person who has not signed in never reaches the tool server");
        server.Approvals.Should().Be(1);

        var everythingShown = string.Join('\n', createdBody, startBody, back, forMemberBody, forAdminBody, toolsBody, events, string.Join('\n', Logs.Entries.Select(entry => entry.ToString())));
        server.IssuedSecrets.Should().NotBeEmpty().And.AllSatisfy(secret => everythingShown.Should().NotContain(secret, "no code or token is in a response, an event, or a log"));
    }

    [Fact]
    public async Task A_callback_completes_only_the_sign_in_of_the_person_who_started_it_and_only_once()
    {
        await using var server = await SdkToolServer.Start(new ToolServerSpec(ServerGeneration.Stateless) { SignIn = new ToolServerSignIn() });
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var outsider = await SeedPerson("outsider");
        var admin = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var asOutsider = await SignIn(outsider.Email, outsider.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";
        var created = await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", server.Url.ToString(), "oauth"));
        var id = created.Connection.Id;
        var start = await PostFor<ToolSignInStart>(asMember, $"{space}/tool-connections/{id}/sign-in", new { });
        var answer = await server.Approve(new Uri(start.AuthorizationUrl!));

        var signedOut = await NewClient().Get(CallbackPath(answer));
        var byOutsider = await ComeBack(asOutsider, answer);
        var byAnotherMember = await ComeBack(admin, answer);
        var withAnotherState = await ComeBack(asMember, answer with { State = "not-the-state" });
        var afterTheOthers = Summary(await (await asMember.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id).SignIn;
        var byThePerson = await ComeBack(asMember, answer);
        var again = await ComeBack(asMember, answer);
        var fromOtherSpace = await asOutsider.Post($"{space}/tool-connections/{id}/sign-in");
        var inOwnSpace = await asOutsider.Post($"/api/spaces/{outsider.SpaceId}/tool-connections/{id}/sign-in");

        signedOut.StatusCode.Should().NotBe(HttpStatusCode.Redirect, "nobody is signed in, so nothing is completed");
        signedOut.StatusCode.Should().BeOneOf(HttpStatusCode.Unauthorized, HttpStatusCode.Found, HttpStatusCode.Forbidden);
        byOutsider.Should().Be("/?tool-sign-in=failed", "a stranger learns nothing, not even which space the sign-in is in");
        byAnotherMember.Should().Be("/?tool-sign-in=failed");
        withAnotherState.Should().Be("/?tool-sign-in=failed");
        afterTheOthers.Should().Be("needs_sign_in", "none of those completed anything");
        byThePerson.Should().StartWith("/?tool-sign-in=connected");
        again.Should().StartWith("/?tool-sign-in=failed", "a sign-in is completed once");
        fromOtherSpace.StatusCode.Should().BeOneOf(HttpStatusCode.NotFound, HttpStatusCode.Forbidden);
        inOwnSpace.StatusCode.Should().Be(HttpStatusCode.NotFound);
        server.Approvals.Should().Be(1);
    }

    [Fact]
    public async Task When_consent_is_withdrawn_the_bot_is_told_the_sign_in_reads_needs_reconnect_and_signing_in_again_mends_it()
    {
        Script = new ScriptedModel(
            [new ToolCallOutput("c1", "calendar__echo", """{"text":"one"}""")],
            [new TextOutput("I could not.")],
            [new ToolCallOutput("c2", "calendar__echo", """{"text":"two"}""")],
            [new TextOutput("Done.")]);
        await using var server = await SdkToolServer.Start(new ToolServerSpec(ServerGeneration.Stateless) { SignIn = new ToolServerSignIn() });
        var alice = await SeedPerson("alice");
        var admin = await SignIn(alice.Email, alice.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";
        var created = await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", server.Url.ToString(), "oauth"));
        var id = created.Connection.Id;
        await SignInToServer(admin, server, space, id);
        var bot = await CreateBot(admin, alice.SpaceId);
        await Grant(alice.SpaceId, alice.UserId, bot.Id, "echo");

        server.WithdrawConsent();
        var refused = await Ask(admin, alice.SpaceId, bot.Id, "Use my calendar");
        var afterRefusal = Summary(await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id);
        await SignInToServer(admin, server, space, id);
        var afterSignIn = Summary(await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id);
        var mended = await Ask(admin, alice.SpaceId, bot.Id, "Use my calendar");

        refused.Status.Should().Be("completed", refused.Error?.Message);
        Script.Requests[1].Should().Contain(message => message.Role == "tool" && message.Summary.Contains("sign in again", StringComparison.Ordinal));
        afterRefusal.SignIn.Should().Be("needs_reconnect");
        afterRefusal.Status.Should().Be("ready", "one person's dead sign-in says nothing about the connection");
        afterSignIn.SignIn.Should().Be("signed_in");
        mended.Status.Should().Be("completed", mended.Error?.Message);
        Script.Requests[3].Should().Contain(new SeenMessage("tool", "c2 = \"echo: two\""));
        server.Approvals.Should().Be(2);
    }

    [Fact]
    public async Task Sign_ins_are_renewed_in_the_background_before_they_run_out_and_one_that_cannot_be_is_marked_before_a_run_finds_out()
    {
        Script = new ScriptedModel([new ToolCallOutput("c1", "calendar__echo", """{"text":"later"}""")], [new TextOutput("Done.")]);
        // Tokens that last ten minutes are inside the fifteen the server renews ahead by, so they are due at once.
        await using var server = await SdkToolServer.Start(new ToolServerSpec(ServerGeneration.Stateless) { SignIn = ShortLived });
        await using var lapsing = await SdkToolServer.Start(new ToolServerSpec(ServerGeneration.Stateless) { SignIn = ShortLived });
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var admin = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";
        var mine = (await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", server.Url.ToString(), "oauth"))).Connection.Id;
        var shared = (await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Mail", lapsing.Url.ToString(), "oauth", SignInScope: "space"))).Connection.Id;
        await SignInToServer(asMember, server, space, mine);
        await SignInToServer(admin, lapsing, space, shared);
        var renewal = Services.GetRequiredService<ToolSignInRenewal>();
        var requestsBefore = server.Requests;

        lapsing.WithdrawConsent();
        var renewed = await renewal.RenewDue(Token);
        var refreshesAfterOneLook = server.Refreshes;
        var forMember = await (await asMember.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token);
        var bot = await CreateBot(admin, alice.SpaceId);
        await Grant(alice.SpaceId, alice.UserId, bot.Id, "echo", mine);
        var run = await Ask(asMember, alice.SpaceId, bot.Id, "Use my calendar");
        var again = await renewal.RenewDue(Token);

        renewed.Should().Be(1, "the member's own sign-in, in their name; the shared one could not be");
        refreshesAfterOneLook.Should().Be(1);
        server.Approvals.Should().Be(1, "renewing asks nobody");
        server.Requests.Should().BeGreaterThan(requestsBefore);
        server.Refreshes.Should().Be(1, "the run renewed nothing, its tokens being good for minutes yet, and a sign-in just renewed is not renewed again at once");
        Summary(forMember, mine).SignIn.Should().Be("signed_in");
        Summary(forMember, shared).SignIn.Should().Be("needs_reconnect", "a sign-in that cannot be renewed says so before a run trips over it");
        run.Status.Should().Be("completed", run.Error?.Message);
        Script.Requests[1].Should().Contain(new SeenMessage("tool", "c1 = \"echo: later\""), "the run uses the renewed tokens");
        again.Should().Be(0, "a pass reports what it renewed, and the second one renewed nothing: one sign-in was renewed a moment ago and the other is marked");
        lapsing.Refreshes.Should().Be(0);
        string.Join('\n', forMember, string.Join('\n', Logs.Entries.Select(entry => entry.ToString())))
            .Should().NotContainAny(server.IssuedSecrets.Concat(lapsing.IssuedSecrets), "no token is in a response or a log");
    }

    [Fact]
    public async Task A_sign_in_service_that_is_down_leaves_the_sign_in_as_it_was_for_the_renewer_and_for_a_run()
    {
        Script = new ScriptedModel(
            [new ToolCallOutput("c1", "calendar__echo", """{"text":"down"}""")],
            [new TextOutput("I could not.")],
            [new ToolCallOutput("c2", "calendar__echo", """{"text":"back"}""")],
            [new TextOutput("Done.")]);
        await using var server = await SdkToolServer.Start(new ToolServerSpec(ServerGeneration.Stateless) { SignIn = ShortLived });
        var alice = await SeedPerson("alice");
        var admin = await SignIn(alice.Email, alice.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";
        var id = (await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", server.Url.ToString(), "oauth"))).Connection.Id;
        await SignInToServer(admin, server, space, id);
        var bot = await CreateBot(admin, alice.SpaceId);
        await Grant(alice.SpaceId, alice.UserId, bot.Id, "echo");
        var renewal = Services.GetRequiredService<ToolSignInRenewal>();

        server.FailRenewals(503);
        var renewedWhileDown = await renewal.RenewDue(Token);
        server.ExpireAccessTokens();
        var runWhileDown = await Ask(admin, alice.SpaceId, bot.Id, "Use my calendar");
        var whileDown = Summary(await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id);
        server.FailRenewals(null);
        var runAfterwards = await Ask(admin, alice.SpaceId, bot.Id, "Use my calendar");

        renewedWhileDown.Should().Be(0);
        runWhileDown.Status.Should().Be("completed", runWhileDown.Error?.Message);
        Script.Requests[1].Should().Contain(message => message.Role == "tool" && message.Summary.Contains("could not renew", StringComparison.Ordinal));
        whileDown.SignIn.Should().Be("signed_in", "a sign-in service that is down has refused nothing: the sign-in is not ended by it");
        runAfterwards.Status.Should().Be("completed", runAfterwards.Error?.Message);
        Script.Requests[3].Should().Contain(new SeenMessage("tool", "c2 = \"echo: back\""));
        server.Approvals.Should().Be(1, "nobody had to sign in again");
    }

    [Fact]
    public async Task One_sign_in_for_the_space_is_an_admins_to_make_and_to_remove_and_serves_every_member()
    {
        Script = new ScriptedModel([new ToolCallOutput("c1", "calendar__echo", """{"text":"shared"}""")], [new TextOutput("Done.")]);
        var clientId = $"known-{Guid.CreateVersion7():N}";
        var clientSecret = NewPassword();
        await using var server = await SdkToolServer.Start(
            new ToolServerSpec(ServerGeneration.Stateless) { SignIn = new ToolServerSignIn { KnownClientId = clientId, RegistersClients = false } });
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var admin = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";
        var request = new CreateToolConnectionRequest(
            "Calendar", server.Url.ToString(), "oauth", ClientId: clientId, ClientSecret: clientSecret, SignInScope: "space", Issuer: server.Url.GetLeftPart(UriPartial.Authority));

        var createdBody = await (await admin.Post($"{space}/tool-connections", request)).Content.ReadAsStringAsync(Token);
        var id = JsonSerializer.Deserialize<ToolConnectionRefresh>(createdBody, JsonSerializerOptions.Web)!.Connection.Id;
        var byMember = await asMember.Post($"{space}/tool-connections/{id}/sign-in");
        await SignInToServer(admin, server, space, id);
        var forMember = await (await asMember.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token);
        var bot = await CreateBot(admin, alice.SpaceId);
        await Grant(alice.SpaceId, alice.UserId, bot.Id, "echo");
        server.ExpireAccessTokens();
        var run = await Ask(asMember, alice.SpaceId, bot.Id, "Use the shared calendar");
        var removedByMember = await asMember.Delete($"{space}/tool-connections/{id}/sign-in");
        var removed = await admin.Delete($"{space}/tool-connections/{id}/sign-in");
        var afterwards = Summary(await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id);

        byMember.StatusCode.Should().Be(HttpStatusCode.Forbidden, "a sign-in every bot run in the space will act as is an admin's decision");
        Summary(forMember, id).Should().Match<ToolConnectionSummary>(connection => connection.SignInScope == "space" && connection.SignIn == "signed_in");
        run.Status.Should().Be("completed", run.Error?.Message);
        Script.Requests[1].Should().Contain(new SeenMessage("tool", "c1 = \"echo: shared\""));
        server.Refreshes.Should().Be(1, "a member's run renews the space's tokens when they run out, and stores the new ones");
        server.ClientsSeen.Should().Equal(clientId);
        server.Registrations.Should().Be(0, "a client id an admin entered is used before any other way");
        removedByMember.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        removed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        afterwards.SignIn.Should().Be("needs_sign_in");
        string.Join('\n', createdBody, forMember, string.Join('\n', Logs.Entries.Select(entry => entry.ToString())))
            .Should().NotContain(clientSecret, "a client secret goes to the vault and nowhere else");
    }

    [Fact]
    public async Task A_sign_in_connection_needs_https_like_a_header_and_validates_its_client()
    {
        var alice = await SeedPerson("alice");
        var admin = await SignIn(alice.Email, alice.Password);
        await AllowPrivateAddresses(alice.SpaceId, allowed: false);
        var space = $"/api/spaces/{alice.SpaceId}";

        var inTheClear = await admin.Post($"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", "http://tools.example.test/mcp", "oauth"));
        var secretAlone = await admin.Post($"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", "https://tools.example.test/mcp", "oauth", ClientSecret: NewPassword()));
        var clientWithNoService = await admin.Post($"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", "https://tools.example.test/mcp", "oauth", ClientId: "known"));
        var serviceWithNoClient = await admin.Post($"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", "https://tools.example.test/mcp", "oauth", Issuer: "https://sign-in.example.test"));
        var serviceInTheClear = await admin.Post(
            $"{space}/tool-connections",
            new CreateToolConnectionRequest("Calendar", "https://tools.example.test/mcp", "oauth", ClientId: "known", Issuer: "http://sign-in.example.test"));
        var unknownScope = await admin.Post($"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", "https://tools.example.test/mcp", "oauth", SignInScope: "everyone"));
        var notASignIn = await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Plain", "https://tools.example.test/mcp"));
        var signInToPlain = await PostFor<ToolSignInStart>(admin, $"{space}/tool-connections/{notASignIn.Connection.Id}/sign-in", new { });
        var document = await NewClient().Get("/oauth/client.json");
        var described = await document.Content.ReadAsStringAsync(Token);

        inTheClear.StatusCode.Should().Be(HttpStatusCode.BadRequest, "tokens would travel where others can read them");
        secretAlone.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        clientWithNoService.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a client id with no service named could be handed to any service the tool server names");
        serviceWithNoClient.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        serviceInTheClear.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        unknownScope.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        notASignIn.Connection.SignIn.Should().BeNull();
        signInToPlain.Step.Should().Be("failed");
        document.StatusCode.Should().Be(HttpStatusCode.OK, "a tool server that reads client documents fetches this without signing in");
        described.Should().Contain("https://drover.example.test/oauth/client.json").And.Contain("https://drover.example.test/oauth/mcp/callback").And.Contain("\"none\"");
    }

    [Theory]
    [InlineData(AppScheme, $"{AppScheme}://tool-sign-in")]
    [InlineData("com.forresttechnologies.drover.client", "com.forresttechnologies.drover.client://tool-sign-in")]
    [InlineData("http://127.0.0.1:53124", "http://127.0.0.1:53124/tool-sign-in")]
    public async Task A_sign_in_started_in_the_app_comes_back_through_a_browser_that_is_signed_in_as_nobody(string appScheme, string appAddress)
    {
        await using var server = await SdkToolServer.Start(new ToolServerSpec(ServerGeneration.Stateless) { SignIn = new ToolServerSignIn() });
        var alice = await SeedPerson("alice");
        var admin = await SignIn(alice.Email, alice.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";
        var created = await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", server.Url.ToString(), "oauth"));
        var id = created.Connection.Id;
        var unknownApp = await PostFor<ToolSignInStart>(admin, $"{space}/tool-connections/{id}/sign-in", new BeginToolSignInRequest("app.example.test"));
        var start = await PostFor<ToolSignInStart>(admin, $"{space}/tool-connections/{id}/sign-in", new BeginToolSignInRequest(appScheme));
        var answer = await server.Approve(new Uri(start.AuthorizationUrl!));

        var page = await NewClient().Get(CallbackPath(answer));
        var words = await page.Content.ReadAsStringAsync(Token);
        var ticket = TicketIn(words, appAddress);
        var whileWaiting = Summary(await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id).SignIn;
        var secondArrival = await NewClient().Get(CallbackPath(answer));
        var signedOut = await NewClient().Post("/api/tool-sign-ins/finish", new FinishToolSignInRequest(ticket));
        var finished = await PostFor<ToolSignInFinish>(admin, "/api/tool-sign-ins/finish", new FinishToolSignInRequest(ticket));
        var again = await PostFor<ToolSignInFinish>(admin, "/api/tool-sign-ins/finish", new FinishToolSignInRequest(ticket));
        var after = Summary(await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id).SignIn;

        unknownApp.Step.Should().Be("failed", "a browser is sent only into DroverHand's own apps");
        page.StatusCode.Should().Be(HttpStatusCode.OK);
        page.Content.Headers.ContentType!.MediaType.Should().Be("text/html");
        words.Should().Contain($"{appAddress}?ticket=").And.NotContain(answer.Code, "nothing the tool server sent goes into the app's address");
        words.Should().NotContain(answer.State!);
        whileWaiting.Should().Be("needs_sign_in", "the browser alone completes nothing");
        secondArrival.StatusCode.Should().Be(HttpStatusCode.Unauthorized, "the code is taken once");
        signedOut.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        finished.Should().Be(new ToolSignInFinish(true, alice.SpaceId, id));
        again.Should().Be(new ToolSignInFinish(false, null, null), "a ticket works once");
        after.Should().Be("signed_in");
    }

    [Theory]
    [InlineData("/native/")]
    [InlineData("/")]
    public async Task A_sign_in_started_in_a_browser_client_comes_back_to_that_client_on_the_connection(string clientPath)
    {
        await using var server = await SdkToolServer.Start(new ToolServerSpec(ServerGeneration.Stateless) { SignIn = new ToolServerSignIn() });
        var alice = await SeedPerson("alice");
        var admin = await SignIn(alice.Email, alice.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";
        var created = await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", server.Url.ToString(), "oauth"));
        var id = created.Connection.Id;
        var start = await PostFor<ToolSignInStart>(admin, $"{space}/tool-connections/{id}/sign-in", new BeginToolSignInRequest(clientPath));

        var back = await ComeBack(admin, await server.Approve(new Uri(start.AuthorizationUrl!)));

        start.Step.Should().Be("redirect", start.Problem);
        back.Should().Be($"{clientPath}?tool-sign-in=connected&space={alice.SpaceId}&connection={id}");
        Summary(await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id).SignIn.Should().Be("signed_in");
    }

    [Theory]
    [InlineData("https://elsewhere.example.test/")]
    [InlineData("//elsewhere.example.test/")]
    [InlineData("/\\elsewhere.example.test/")]
    [InlineData("/native")]
    [InlineData("/native/../elsewhere/")]
    [InlineData("/elsewhere/")]
    [InlineData("http://localhost:53124")]
    [InlineData("http://127.0.0.1.elsewhere.example.test:53124")]
    [InlineData("http://127.0.0.1:53124/")]
    [InlineData("http://127.0.0.1:53124/elsewhere")]
    [InlineData("http://user@127.0.0.1:53124")]
    [InlineData("http://127.0.0.1:0")]
    [InlineData("http://127.0.0.1:70000")]
    [InlineData("http://127.0.0.1:+53124")]
    [InlineData("https://127.0.0.1:53124")]
    [InlineData("http://[::1]:53124")]
    [InlineData("javascript:alert(1)")]
    [InlineData("com.forresttechnologies.drover.client.elsewhere")]
    [InlineData("")]
    public async Task A_return_address_outside_the_allow_list_is_refused_before_anything_is_started(string returnTo)
    {
        var alice = await SeedPerson("alice");
        var admin = await SignIn(alice.Email, alice.Password);
        var space = $"/api/spaces/{alice.SpaceId}";
        var created = await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", "https://tools.example.test/mcp", "oauth"));

        var start = await PostFor<ToolSignInStart>(admin, $"{space}/tool-connections/{created.Connection.Id}/sign-in", new BeginToolSignInRequest(returnTo));

        start.Step.Should().Be("failed", "a browser is sent back only into DroverHand's own apps and clients");
        start.AuthorizationUrl.Should().BeNull();
        start.Problem.Should().Be("This server does not know where the sign-in should return to.");
    }

    [Fact]
    public async Task A_ticket_ends_only_the_sign_in_of_the_person_who_started_it()
    {
        await using var server = await SdkToolServer.Start(new ToolServerSpec(ServerGeneration.Stateless) { SignIn = new ToolServerSignIn() });
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var admin = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        await AllowPrivateAddresses(alice.SpaceId);
        var space = $"/api/spaces/{alice.SpaceId}";
        var created = await PostFor<ToolConnectionRefresh>(admin, $"{space}/tool-connections", new CreateToolConnectionRequest("Calendar", server.Url.ToString(), "oauth"));
        var id = created.Connection.Id;
        var start = await PostFor<ToolSignInStart>(asMember, $"{space}/tool-connections/{id}/sign-in", new BeginToolSignInRequest(AppScheme));
        var page = await NewClient().Get(CallbackPath(await server.Approve(new Uri(start.AuthorizationUrl!))));
        var ticket = TicketIn(await page.Content.ReadAsStringAsync(Token));

        var byAnother = await PostFor<ToolSignInFinish>(admin, "/api/tool-sign-ins/finish", new FinishToolSignInRequest(ticket));
        var byThePerson = await PostFor<ToolSignInFinish>(asMember, "/api/tool-sign-ins/finish", new FinishToolSignInRequest(ticket));
        var forMember = Summary(await (await asMember.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id).SignIn;
        var forAdmin = Summary(await (await admin.Get($"{space}/tool-connections")).Content.ReadAsStringAsync(Token), id).SignIn;

        byAnother.Should().Be(new ToolSignInFinish(false, null, null), "another person learns nothing, not even which connection it was");
        byThePerson.Should().Be(new ToolSignInFinish(false, null, null), "a ticket somebody else presented is spent");
        forMember.Should().Be("needs_sign_in");
        forAdmin.Should().Be("needs_sign_in");
    }

    #endregion

    #region Test Operations

    private const string AppScheme = "com.forresttechnologies.drover.preview";

    private static string TicketIn(string page, string appAddress = $"{AppScheme}://tool-sign-in")
    {
        var marker = $"{appAddress}?ticket=";
        var from = page.IndexOf(marker, StringComparison.Ordinal) + marker.Length;
        return page[from..page.IndexOf('"', from)];
    }

    private static ToolServerSignIn ShortLived => new() { TokenLifetime = TimeSpan.FromMinutes(10) };

    private static string CallbackPath(SignInAnswer answer) =>
        $"/oauth/mcp/callback?code={Uri.EscapeDataString(answer.Code)}&state={Uri.EscapeDataString(answer.State ?? string.Empty)}&iss={Uri.EscapeDataString(answer.Issuer ?? string.Empty)}";

    /// <summary>The person's browser arriving back from the tool server's sign-in page. Returns where Drover sends it next.</summary>
    private static async Task<string> ComeBack(ApiClient browser, SignInAnswer answer)
    {
        var response = await browser.Get(CallbackPath(answer));
        response.StatusCode.Should().Be(HttpStatusCode.Redirect, await response.Content.ReadAsStringAsync(Token));
        return response.Headers.Location!.ToString();
    }

    private static async Task SignInToServer(ApiClient person, SdkToolServer server, string space, Guid connectionId)
    {
        var start = await PostFor<ToolSignInStart>(person, $"{space}/tool-connections/{connectionId}/sign-in", new { });
        start.Step.Should().Be("redirect", start.Problem);
        (await ComeBack(person, await server.Approve(new Uri(start.AuthorizationUrl!)))).Should().StartWith("/?tool-sign-in=connected");
    }

    private static ToolConnectionSummary Summary(string listBody, Guid connectionId) =>
        JsonSerializer.Deserialize<List<ToolConnectionSummary>>(listBody, JsonSerializerOptions.Web)!.Single(connection => connection.Id == connectionId);

    private static async Task<RunSummary> Ask(ApiClient person, Guid spaceId, Guid botId, string text)
    {
        var space = $"/api/spaces/{spaceId}";
        var thread = await PostFor<ThreadSummary>(person, $"{space}/bots/{botId}/threads", new CreateThreadRequest(null));
        var sent = await PostFor<SendMessageResponse>(person, $"{space}/threads/{thread.Id}/messages", new SendMessageRequest(text));
        return await WaitForRun(person, spaceId, sent.Run.Id);
    }

    #endregion
}
