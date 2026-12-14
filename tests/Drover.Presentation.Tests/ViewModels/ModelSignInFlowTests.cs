namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// Connecting a model with a person's own plan: choose the provider, approve in the browser, done. Every state of the
/// connect screen and of a sign-in connection on Models has its one sentence and at most one action, against a fake
/// server and a fake listener. The provider here is a sample; the real names come from the server.
/// </summary>
public sealed class ModelSignInFlowTests : IDisposable
{
    #region Private Fields

    private const string KindsPath = "/api/model-provider-kinds";

    private static readonly Guid spaceId = Samples.Session().Spaces[0].Id;

    private static readonly string space = $"/api/spaces/{spaceId}/model-connections";

    private static readonly Guid attemptId = Guid.NewGuid();

    private static readonly ModelConnectionSummary signedIn = new(
        Guid.NewGuid(), "Sample plan", "sample_plan_signin", null, false, "ready", null, [], null, null,
        new ModelSignInSummary(ModelSignInStatuses.Active, "sam@example.test"));

    private readonly FakeServer server = new();

    private readonly FakeModelSignInListener listener = new();

    private readonly SessionState session;

    private readonly List<string> opened = [];

    #endregion

    #region Constructors

    public ModelSignInFlowTests()
    {
        session = new(server.CreateApi(), new ShareInbox());
        server.Answer("GET", "/api/session", Samples.Session());
        server.Answer("GET", KindsPath, WithPlan());
        server.Answer("POST", $"{space}/sign-in", new ModelSignInStarted(attemptId, "https://auth.example.test/authorize?state=sample", ModelSignInWaits.Return));
        server.Answer("POST", $"{space}/sign-in/{attemptId}/finish", signedIn);
    }

    #endregion

    #region Public Methods

    public void Dispose() => server.Dispose();

    [Fact]
    public async Task A_sign_in_that_uses_an_account_and_not_a_plan_says_account_in_every_line()
    {
        var kind = new ModelProviderKindResponse("sample_account_signin", "Sample account", "required", "fixed", null, null, false, [], SignIn: true, SignInName: "Sample", PersonalPlan: false);
        server.Answer("POST", $"{space}/sign-in", new ModelSignInStarted(attemptId, "https://auth.example.test/authorize?state=sample", ModelSignInWaits.Return));
        server.Answer("POST", $"{space}/sign-in/{attemptId}/finish", signedIn with { Kind = kind.Kind });
        var flow = new ModelSignInFlow(server.CreateApi(), listener, NullLogger.Instance);

        flow.Show(kind);
        var ready = flow.PlanLine;
        var running = flow.Start(spaceId, Open);
        await Until(() => opened.Count == 1);
        listener.Current!.Bring("code=sample-code&state=sample");
        await running;

        ready.Should().Be("Uses your own Sample account. DroverHand does not charge for it.");
        flow.Sentence.Should().Be("Signed in as sam@example.test. Your bots can use your Sample account.");
    }

    [Fact]
    public async Task Choosing_a_plan_shows_one_button_and_one_line_and_no_key_or_address()
    {
        var model = await Chosen();

        model.Named.Options.Select(option => option.Label).Should().Contain("Sample plan");
        model.ShowsSignIn.Should().BeTrue();
        model.Named.ShowsKey.Should().BeFalse();
        model.Named.ShowsAddress.Should().BeFalse();
        model.SignIn.Stage.Should().Be(ModelSignInStage.Ready);
        model.SignIn.ActionWords.Should().Be("Continue with Sample");
        model.SignIn.PlanLine.Should().Be("Uses your own Sample plan. DroverHand does not charge for it.");
        model.SignIn.Sentence.Should().BeNull();
    }

    [Fact]
    public async Task Approving_in_the_browser_ends_signed_in_with_the_persons_own_account_and_no_token_on_the_device()
    {
        var model = await Chosen();

        var running = model.ActOnSignIn(Open);
        model.SignIn.Stage.Should().Be(ModelSignInStage.Waiting);
        model.SignIn.Sentence.Should().Be("Finish signing in in your browser.");
        model.SignIn.ActionWords.Should().Be("Cancel");
        await Until(() => opened.Count == 1);
        listener.Current!.Bring("code=sample-code&state=sample");
        await running;

        opened.Should().Equal("https://auth.example.test/authorize?state=sample");
        JsonSerializer.Deserialize<StartModelSignInRequest>(server.Sent("POST", $"{space}/sign-in").Single(), JsonSerializerOptions.Web)
            .Should().Be(new StartModelSignInRequest("sample_plan_signin", FakeModelSignInListener.RedirectUri.AbsoluteUri));
        JsonSerializer.Deserialize<FinishModelSignInRequest>(server.Sent("POST", $"{space}/sign-in/{attemptId}/finish").Single(), JsonSerializerOptions.Web)!
            .Query.Should().Be("code=sample-code&state=sample");
        model.SignIn.Stage.Should().Be(ModelSignInStage.Done);
        model.SignIn.Sentence.Should().Be("Signed in as sam@example.test. Your bots can use your Sample plan.");
        model.SignIn.ActionWords.Should().BeNull();
        model.Passed.Should().BeTrue("the step can go on once the person is signed in");
        model.Connection.Should().BeEquivalentTo(signedIn);
        listener.Current.Disposed.Should().BeTrue("the listener closes once the return is handed on");
    }

    [Fact]
    public async Task Cancelling_ends_with_its_sentence_and_the_button_starts_again()
    {
        var model = await Chosen();

        var running = model.ActOnSignIn(Open);
        await Until(() => opened.Count == 1);
        await model.ActOnSignIn(Open);
        await running;

        model.SignIn.Stage.Should().Be(ModelSignInStage.Ended);
        model.SignIn.Sentence.Should().Be("Sign-in was cancelled.");
        model.SignIn.ActionWords.Should().Be("Continue with Sample");
        server.Sent("POST", $"{space}/sign-in/{attemptId}/finish").Should().BeEmpty();
    }

    [Fact]
    public async Task A_sign_in_that_takes_over_ten_minutes_says_so()
    {
        var time = new FakeTimeProvider();
        var flow = new ModelSignInFlow(server.CreateApi(), listener, NullLogger.Instance, time);
        flow.Show(WithPlan().Single(kind => kind.SignIn));

        var running = flow.Start(spaceId, Open);
        await Until(() => opened.Count == 1);
        time.Advance(ModelSignInFlow.Patience);
        await running;

        flow.Sentence.Should().Be("Sign-in took too long.");
        flow.ActionWords.Should().Be("Continue with Sample");
    }

    [Fact]
    public async Task A_refusal_the_server_explains_shows_its_sentence_with_the_button()
    {
        var notAllowed = "ChatGPT signed you in but did not allow plan use. Try again and allow it.";
        server.Refuse("POST", $"{space}/sign-in/{attemptId}/finish", HttpStatusCode.BadRequest, notAllowed);
        var model = await Chosen();

        var running = model.ActOnSignIn(Open);
        await Until(() => opened.Count == 1);
        listener.Current!.Bring("code=sample-code&state=sample");
        await running;

        model.SignIn.Stage.Should().Be(ModelSignInStage.Ended);
        model.SignIn.Sentence.Should().Be(notAllowed);
        model.SignIn.ActionWords.Should().Be("Continue with Sample");
    }

    [Fact]
    public async Task A_kind_this_server_does_not_offer_says_so_and_offers_a_key_instead()
    {
        var notAvailable = "Signing in with a personal plan is not available on this server. You can add an API key instead.";
        server.Refuse("POST", $"{space}/sign-in", HttpStatusCode.Forbidden, notAvailable);
        var model = await Chosen();

        await model.ActOnSignIn(Open);

        model.SignIn.Stage.Should().Be(ModelSignInStage.NotAvailable);
        model.SignIn.Sentence.Should().Be(notAvailable);
        model.SignIn.ActionWords.Should().Be("Add a key");
        opened.Should().BeEmpty();
        await model.ActOnSignIn(Open);
        model.Named.Choice.Should().Be("venice", "\"Add a key\" moves to the first provider the server offers that takes one");
        model.Named.ShowsKey.Should().BeTrue();
    }

    [Fact]
    public async Task A_device_that_could_not_listen_now_says_what_to_do_and_tries_again()
    {
        listener.Fails = true;
        var model = await Chosen();

        await model.ActOnSignIn(Open);

        model.SignIn.Stage.Should().Be(ModelSignInStage.CannotListen);
        model.SignIn.Sentence.Should().Be("DroverHand could not listen for the sign-in on this device. Close other apps that are signing in and try again.");
        model.SignIn.ActionWords.Should().Be("Try again");
        server.Sent("POST", $"{space}/sign-in").Should().BeEmpty();
    }

    [Fact]
    public async Task A_head_that_cannot_listen_shows_the_code_opens_the_page_and_ends_signed_in_with_nothing_pasted()
    {
        listener.CanListen = false;
        server.Answer("POST", $"{space}/sign-in", new ModelSignInStarted(attemptId, "https://auth.example.test/device", ModelSignInWaits.Poll, "WXYZ-1234"));
        server.AnswerInTurn("GET", $"{space}/sign-in/{attemptId}", new ModelSignInProgress(ModelSignInStatuses.Waiting, null), new ModelSignInProgress(ModelSignInStatuses.Done, signedIn));
        var model = await Chosen();

        model.SignIn.Stage.Should().Be(ModelSignInStage.Ready, "a head that cannot listen offers the same one entry and button");
        model.SignIn.ActionWords.Should().Be("Continue with Sample");
        var running = model.ActOnSignIn(Open);
        await Until(() => model.SignIn.Stage is ModelSignInStage.Code);

        model.SignIn.Sentence.Should().Be("Enter this code at auth.example.test/device:");
        model.SignIn.Code.Should().Be("WXYZ-1234");
        model.SignIn.ActionWords.Should().Be("Cancel");
        model.SignIn.ShowsPaste.Should().BeFalse("nothing is pasted for a code");
        await Until(() => opened.Count == 1);
        opened.Should().Equal("https://auth.example.test/device");
        await running;

        JsonSerializer.Deserialize<StartModelSignInRequest>(server.Sent("POST", $"{space}/sign-in").Single(), JsonSerializerOptions.Web)
            .Should().Be(new StartModelSignInRequest("sample_plan_signin", null));
        listener.Opened.Should().Be(0);
        server.Sent("POST", $"{space}/sign-in/{attemptId}/finish").Should().BeEmpty("the server finishes a code by itself");
        model.SignIn.Stage.Should().Be(ModelSignInStage.Done);
        model.SignIn.Sentence.Should().Be("Signed in as sam@example.test. Your bots can use your Sample plan.");
        model.SignIn.Code.Should().BeNull();
        model.Connection.Should().BeEquivalentTo(signedIn);
    }

    [Fact]
    public async Task A_phone_resumes_the_same_code_sign_in_after_its_progress_request_was_interrupted()
    {
        listener.CanListen = false;
        var time = new FakeTimeProvider();
        var path = $"{space}/sign-in/{attemptId}";
        server.Answer("POST", $"{space}/sign-in",
            new ModelSignInStarted(attemptId, "https://auth.example.test/device", ModelSignInWaits.Poll, "WXYZ-1234"));
        server.Fail("GET", path, new TaskCanceledException("Android suspended the request."));
        var flow = new ModelSignInFlow(server.CreateApi(timeProvider: time), listener, NullLogger.Instance, time);
        flow.Show(WithPlan().Single(kind => kind.SignIn));

        var running = flow.Start(spaceId, Open);
        await Until(() => opened.Count == 1);
        await AdvanceUntil(time, () => server.Sent("GET", path).Count() == 1);
        flow.Stage.Should().Be(ModelSignInStage.Code, "the server still owns the approved attempt");
        server.Answer("GET", path, new ModelSignInProgress(ModelSignInStatuses.Done, signedIn));
        await AdvanceUntil(time, () => server.Sent("GET", path).Count() == 2);
        await Until(() => flow.Stage is ModelSignInStage.Done);
        await running;

        server.Sent("POST", $"{space}/sign-in").Should()
            .ContainSingle("the existing attempt resumes without another authorization");
        server.Sent("GET", path).Should().HaveCount(2);
        flow.Stage.Should().Be(ModelSignInStage.Done);
        flow.Connection.Should().BeEquivalentTo(signedIn);
    }

    [Fact]
    public async Task Cancelling_a_code_stops_the_servers_poll()
    {
        listener.CanListen = false;
        var path = $"{space}/sign-in/{attemptId}";
        server.Answer("POST", $"{space}/sign-in",
            new ModelSignInStarted(attemptId, "https://auth.example.test/device", ModelSignInWaits.Poll, "WXYZ-1234"));
        server.Answer("DELETE", path, HttpStatusCode.NoContent);
        server.Hold("GET", path);
        var model = await Chosen();

        var running = model.ActOnSignIn(Open);
        await Until(() => model.SignIn.Stage is ModelSignInStage.Code);
        await model.ActOnSignIn(Open);
        await running;

        server.Sent("DELETE", path).Should().ContainSingle();
        model.SignIn.Stage.Should().Be(ModelSignInStage.Ended);
        model.SignIn.Sentence.Should().Be("Sign-in was cancelled.");
    }

    [Fact]
    public async Task Cancelling_while_the_server_saves_the_sign_in_tells_the_person_to_check_models()
    {
        listener.CanListen = false;
        var path = $"{space}/sign-in/{attemptId}";
        server.Answer("POST", $"{space}/sign-in",
            new ModelSignInStarted(attemptId, "https://auth.example.test/device", ModelSignInWaits.Poll, "WXYZ-1234"));
        server.Refuse("DELETE", path, HttpStatusCode.Conflict,
            "This sign-in already ended or is finishing. Check Models for the result.");
        server.Hold("GET", path);
        var model = await Chosen();

        var running = model.ActOnSignIn(Open);
        await Until(() => model.SignIn.Stage is ModelSignInStage.Code);
        await model.ActOnSignIn(Open);
        await running;

        server.Sent("DELETE", path).Should().ContainSingle();
        model.SignIn.Stage.Should().Be(ModelSignInStage.Ended);
        model.SignIn.Sentence.Should().Be("This sign-in already ended or is finishing. Check Models for the result.");
        model.SignIn.Code.Should().BeNull();
    }

    [Fact]
    public async Task A_code_that_runs_out_says_so_and_get_a_new_code_starts_again()
    {
        listener.CanListen = false;
        server.Answer("POST", $"{space}/sign-in", new ModelSignInStarted(attemptId, "https://auth.example.test/device", ModelSignInWaits.Poll, "WXYZ-1234"));
        server.AnswerInTurn("GET", $"{space}/sign-in/{attemptId}", new ModelSignInProgress(ModelSignInStatuses.Expired, null), new ModelSignInProgress(ModelSignInStatuses.Done, signedIn));
        var model = await Chosen();

        await model.ActOnSignIn(Open);

        model.SignIn.Stage.Should().Be(ModelSignInStage.CodeRanOut);
        model.SignIn.Sentence.Should().Be("The code ran out.");
        model.SignIn.ActionWords.Should().Be("Get a new code");
        model.SignIn.Code.Should().BeNull();
        await model.ActOnSignIn(Open);
        server.Sent("POST", $"{space}/sign-in").Should().HaveCount(2, "a new code is a new attempt");
        model.SignIn.Stage.Should().Be(ModelSignInStage.Done);
    }

    [Fact]
    public async Task A_code_the_provider_refused_shows_the_servers_sentence_and_starts_again()
    {
        listener.CanListen = false;
        const string TurnItOn = "ChatGPT refused the code. Turn on device code sign-in in ChatGPT's security settings, then try again.";
        server.Answer("POST", $"{space}/sign-in", new ModelSignInStarted(attemptId, "https://auth.example.test/device", ModelSignInWaits.Poll, "WXYZ-1234"));
        server.Answer("GET", $"{space}/sign-in/{attemptId}", new ModelSignInProgress(ModelSignInStatuses.Refused, null, TurnItOn));
        var model = await Chosen();

        await model.ActOnSignIn(Open);

        model.SignIn.Stage.Should().Be(ModelSignInStage.Ended);
        model.SignIn.Sentence.Should().Be(TurnItOn);
        model.SignIn.ActionWords.Should().Be("Continue with Sample");
    }

    [Fact]
    public async Task A_page_the_device_will_not_open_by_itself_still_leaves_the_code_on_the_screen()
    {
        listener.CanListen = false;
        server.Answer("POST", $"{space}/sign-in", new ModelSignInStarted(attemptId, "https://auth.example.test/device", ModelSignInWaits.Poll, "WXYZ-1234"));
        server.Answer("GET", $"{space}/sign-in/{attemptId}", new ModelSignInProgress(ModelSignInStatuses.Done, signedIn));
        var model = await Chosen();

        await model.ActOnSignIn(_ => throw new DeviceCallFailedException("A browser blocked the window."));

        model.SignIn.Stage.Should().Be(ModelSignInStage.Done);
    }

    [Fact]
    public async Task A_kind_that_shows_a_code_to_paste_takes_it_says_when_it_did_not_work_and_takes_another()
    {
        listener.CanListen = false;
        server.Answer("POST", $"{space}/sign-in", new ModelSignInStarted(attemptId, "https://auth.example.test/authorize?state=sample", ModelSignInWaits.Paste));
        server.Refuse("POST", $"{space}/sign-in/{attemptId}/finish", HttpStatusCode.BadRequest, "Sign-in was cancelled.");
        server.Answer("GET", $"{space}/sign-in/{attemptId}", new ModelSignInProgress(ModelSignInStatuses.Waiting, null));
        var model = await Chosen();

        var running = model.ActOnSignIn(Open);
        await Until(() => model.SignIn.Stage is ModelSignInStage.Paste);
        model.SignIn.Sentence.Should().Be("Sign in in your browser, then paste the code it shows.");
        model.SignIn.ShowsPaste.Should().BeTrue();
        model.SignIn.OffersCancel.Should().BeTrue();
        model.SignIn.ActionWords.Should().Be("Continue");
        model.SignIn.PageWords.Should().Be("auth.example.test/authorize", "the page is named without its address's query");
        await model.ActOnSignIn(Open);
        server.Sent("POST", $"{space}/sign-in/{attemptId}/finish").Should().BeEmpty("an empty field sends nothing");

        model.SignIn.PastedCode = "typo";
        await model.ActOnSignIn(Open);
        await Until(() => model.SignIn.Sentence == "That code did not work. Copy it again from the browser page.");
        model.SignIn.Stage.Should().Be(ModelSignInStage.Paste);
        model.SignIn.ActionWords.Should().Be("Continue");

        server.Answer("POST", $"{space}/sign-in/{attemptId}/finish", signedIn);
        model.SignIn.PastedCode = "  sample-code#sample  ";
        await model.ActOnSignIn(Open);
        await running;

        JsonSerializer.Deserialize<FinishModelSignInRequest>(server.Sent("POST", $"{space}/sign-in/{attemptId}/finish").Last(), JsonSerializerOptions.Web)!
            .Query.Should().Be("sample-code#sample");
        model.SignIn.Stage.Should().Be(ModelSignInStage.Done);
    }

    [Fact]
    public async Task Cancelling_a_paste_ends_with_its_sentence()
    {
        listener.CanListen = false;
        server.Answer("POST", $"{space}/sign-in", new ModelSignInStarted(attemptId, "https://auth.example.test/authorize?state=sample", ModelSignInWaits.Paste));
        var model = await Chosen();

        var running = model.ActOnSignIn(Open);
        await Until(() => model.SignIn.Stage is ModelSignInStage.Paste);
        model.SignIn.Cancel();
        await running;

        model.SignIn.Stage.Should().Be(ModelSignInStage.Ended);
        model.SignIn.Sentence.Should().Be("Sign-in was cancelled.");
    }

    [Fact]
    public async Task A_kind_that_returns_to_the_server_is_followed_on_a_head_that_cannot_listen()
    {
        listener.CanListen = false;
        var path = $"{space}/sign-in/{attemptId}";
        server.Answer("GET", path, new ModelSignInProgress(ModelSignInStatuses.Done, signedIn));
        var hold = server.Hold("GET", path);
        var model = await Chosen();

        var running = model.ActOnSignIn(async address =>
        {
            await Open(address);
            throw new DeviceCallFailedException("A browser blocked the window.");
        });
        await Until(() => opened.Count == 1);
        model.SignIn.Page.Should().Be("https://auth.example.test/authorize?state=sample");
        model.SignIn.PageWords.Should().Be("auth.example.test/authorize");

        hold.SetResult();
        await running;

        server.Sent("POST", $"{space}/sign-in/{attemptId}/finish").Should().BeEmpty("the browser came back to the server");
        model.SignIn.Stage.Should().Be(ModelSignInStage.Done);
        model.SignIn.Page.Should().BeNull();
    }

    [Fact]
    public async Task A_desktop_listens_where_the_kind_says_its_provider_sends_the_browser_back()
    {
        server.Answer("GET", KindsPath, (ModelProviderKindResponse[])[
            .. SampleProviders.WithOwnWire(),
            new("sample_plan_signin", "Sample plan", "required", "fixed", null, null, false, [], SignIn: true, SignInName: "Sample", SignInReturn: "http://localhost:53692/callback"),
        ]);
        var model = await Chosen();

        var running = model.ActOnSignIn(Open);
        await Until(() => opened.Count == 1);
        listener.Current!.Bring("code=sample-code&state=sample");
        await running;

        listener.Wanted.Should().Be(new Uri("http://localhost:53692/callback"));
    }

    [Fact]
    public async Task A_sign_in_connection_on_models_says_the_callers_own_state_and_its_one_action()
    {
        var ended = signedIn with { Id = Guid.NewGuid(), SignIn = new(ModelSignInStatuses.NeedsSignIn, "sam@example.test") };
        var never = signedIn with { Id = Guid.NewGuid(), SignIn = new(ModelSignInStatuses.None, null) };
        var keyed = signedIn with { Id = Guid.NewGuid(), Kind = "venice", SignIn = null };
        var signedOut = signedIn with { Id = Guid.NewGuid(), SignIn = new(ModelSignInStatuses.SignedOut, null) };
        server.Answer("GET", space, (ModelConnectionSummary[])[signedIn, ended, never, keyed, signedOut]);
        var model = Models();

        await model.Open();

        model.SignInFacts(signedIn).Should().Be("sam@example.test");
        model.SignInFacts(signedIn with { SignIn = new(ModelSignInStatuses.Active, null) }).Should().Be("Using Sample plan");
        model.SignInActionWords(signedIn).Should().BeNull();
        model.StatusOf(signedIn).Should().Be((BadgeKind.Neutral, "Catalog available"));
        model.SignInKindOf(signedIn)!.UsagePage.Should().Be("https://usage.example.test/");
        model.SignInFacts(ended).Should().Be("Your Sample sign-in has ended.");
        model.SignInActionWords(ended).Should().Be("Sign in again");
        model.SignInFacts(never).Should().Be("Sign in with your own Sample plan to use it.");
        model.SignInActionWords(never).Should().Be("Continue with Sample");
        model.SignInFacts(keyed).Should().BeNull("a key connection keeps its own facts");
        model.SignInFacts(signedOut).Should().Be("Signed out of your Sample plan.");
        model.SignInActionWords(signedOut).Should().Be("Continue with Sample");
    }

    [Theory]
    [InlineData(ModelSignInStatuses.NeedsSignIn)]
    [InlineData(ModelSignInStatuses.Active)]
    public async Task Sign_in_again_starts_the_flow_at_once_from_the_card(string status)
    {
        var connection = signedIn with { SignIn = new(status, "sam@example.test") };
        server.AnswerInTurn("GET", space, (ModelConnectionSummary[])[connection], (ModelConnectionSummary[])[signedIn]);
        var model = Models();
        await model.Open();

        var running = model.SignInAgain(connection, Open);
        await Until(() => opened.Count == 1);
        model.SigningInTo.Should().Be(connection.Id);
        listener.Current!.Bring("code=sample-code&state=sample");
        await running;

        model.SignIn.Stage.Should().Be(ModelSignInStage.Done);
        model.SigningInTo.Should().BeNull();
        model.Connections.Should().ContainSingle().Which.SignIn!.Status.Should().Be(ModelSignInStatuses.Active);
    }

    [Fact]
    public async Task Signing_signedOutasks_nothing_and_removes_the_callers_own_sign_in()
    {
        server.Answer("GET", space, (ModelConnectionSummary[])[signedIn]);
        server.Answer("DELETE", $"{space}/{signedIn.Id}/sign-in", HttpStatusCode.NoContent);
        var model = Models();
        await model.Open();

        await model.SignOut(signedIn);

        server.Requests.Should().Contain(request => request.Method == "DELETE" && request.Path == $"{space}/{signedIn.Id}/sign-in");
        model.Notice.Should().Be("Signed out of Sample plan.");
    }

    #endregion

    #region Private Methods

    private async Task<ConnectModelViewModel> Chosen()
    {
        var model = new ConnectModelViewModel(server.CreateApi(), session, new Navigator(), listener, NullLogger<ConnectModelViewModel>.Instance);
        await model.Open();
        model.ChooseProvider("sample_plan_signin");
        return model;
    }

    private ModelConnectionsViewModel Models() =>
        new(server.CreateApi(), session, new(server.CreateApi(), session, NullLogger<SpaceVoice>.Instance), listener, NullLogger<ModelConnectionsViewModel>.Instance);

    private Task Open(string address)
    {
        opened.Add(address);
        return Task.CompletedTask;
    }

    private static async Task Until(Func<bool> condition)
    {
        for (var tries = 0; tries < 200 && !condition(); tries++)
        {
            await Task.Delay(10, TestContext.Current.CancellationToken);
        }

        condition().Should().BeTrue();
    }

    private static async Task AdvanceUntil(FakeTimeProvider time, Func<bool> condition)
    {
        for (var tries = 0; tries < 10 && !condition(); tries++)
        {
            time.Advance(ModelSignInFlow.ReadEvery);
            await Task.Delay(10, TestContext.Current.CancellationToken);
        }

        condition().Should().BeTrue();
    }

    /// <summary>The kinds a server offers with a sample sign-in kind beside a key kind with its own wire.</summary>
    private static ModelProviderKindResponse[] WithPlan() =>
    [
        .. SampleProviders.WithOwnWire(),
        new("sample_plan_signin", "Sample plan", "required", "fixed", null, null, false, [], SignIn: true, SignInName: "Sample", UsagePage: "https://usage.example.test/", PersonalPlan: true, ChecksCatalogOnly: true),
    ];

    #endregion
}
