namespace Drover.Engine.Tests.Git;

/// <summary>Git sign-ins held in memory: who may read one, how often the host is asked, and when one ends.</summary>
public sealed class GitSignInsTests
{
    #region Private Fields

    private static readonly Guid spaceId = Guid.CreateVersion7();

    private static readonly Guid userId = Guid.CreateVersion7();

    private readonly FakeTimeProvider time = new(DateTimeOffset.Parse("2026-11-30T12:00:00Z", CultureInfo.InvariantCulture));

    private readonly ScriptedHost host = new();

    #endregion

    #region Polling

    [Fact]
    public async Task The_host_is_asked_at_most_once_per_interval_however_often_the_person_looks()
    {
        var signIns = SignIns();
        var begun = await signIns.Begin(spaceId, userId, host.Kind, Token);

        await signIns.Check(spaceId, userId, begun.AttemptId, Token);
        host.Polls.Should().Be(0, "the interval has not passed");
        time.Advance(TimeSpan.FromSeconds(5));
        await signIns.Check(spaceId, userId, begun.AttemptId, Token);
        await signIns.Check(spaceId, userId, begun.AttemptId, Token);

        host.Polls.Should().Be(1);
    }

    [Fact]
    public async Task A_slow_down_lengthens_the_wait()
    {
        var signIns = SignIns();
        var begun = await signIns.Begin(spaceId, userId, host.Kind, Token);
        host.Next = GitSignInPoll.SlowDown;
        time.Advance(TimeSpan.FromSeconds(5));
        await signIns.Check(spaceId, userId, begun.AttemptId, Token);
        host.Next = GitSignInPoll.Waiting;

        time.Advance(TimeSpan.FromSeconds(9));
        await signIns.Check(spaceId, userId, begun.AttemptId, Token);
        host.Polls.Should().Be(1, "five seconds were added to the wait");
        time.Advance(TimeSpan.FromSeconds(1));
        await signIns.Check(spaceId, userId, begun.AttemptId, Token);

        host.Polls.Should().Be(2);
    }

    [Fact]
    public async Task A_code_that_runs_out_ends_the_sign_in_without_asking_the_host()
    {
        var signIns = SignIns();
        var begun = await signIns.Begin(spaceId, userId, host.Kind, Token);

        time.Advance(TimeSpan.FromMinutes(16));
        var look = await signIns.Check(spaceId, userId, begun.AttemptId, Token);

        look.State.Should().Be(GitSignInState.Expired);
        host.Polls.Should().Be(0);
    }

    #endregion

    #region Choosing

    [Fact]
    public async Task An_approved_sign_in_offers_its_accounts_to_its_own_person_for_ten_minutes()
    {
        var signIns = SignIns();
        var begun = await signIns.Begin(spaceId, userId, host.Kind, Token);
        host.Next = new GitSignInPoll(GitSignInState.Done, [new GitHostAccount("7", "barn-works", GitAccountKind.Organization)]);
        time.Advance(TimeSpan.FromSeconds(5));

        var look = await signIns.Check(spaceId, userId, begun.AttemptId, Token);

        look.State.Should().Be(GitSignInState.Done);
        signIns.Choice(spaceId, userId, begun.AttemptId, "7").Should().NotBeNull();
        signIns.Choice(spaceId, Guid.CreateVersion7(), begun.AttemptId, "7").Should().BeNull("another person cannot use it");
        signIns.Choice(Guid.CreateVersion7(), userId, begun.AttemptId, "7").Should().BeNull("another space cannot use it");
        signIns.Choice(spaceId, userId, begun.AttemptId, "8").Should().BeNull("only accounts the host listed");
        (await signIns.Check(spaceId, Guid.CreateVersion7(), begun.AttemptId, Token)).State.Should().BeNull();
        time.Advance(GitSignIns.ChoiceLifetime);
        signIns.Choice(spaceId, userId, begun.AttemptId, "7").Should().BeNull("the choice ran out");
    }

    [Fact]
    public async Task Starting_again_ends_the_earlier_sign_in()
    {
        var signIns = SignIns();
        var first = await signIns.Begin(spaceId, userId, host.Kind, Token);

        await signIns.Begin(spaceId, userId, host.Kind, Token);

        (await signIns.Check(spaceId, userId, first.AttemptId, Token)).State.Should().BeNull();
    }

    [Fact]
    public async Task A_host_that_is_not_set_up_or_not_offered_refuses_with_a_sentence()
    {
        var signIns = SignIns();
        host.SetupProblem = "Set the app up first.";

        (await signIns.Begin(spaceId, userId, host.Kind, Token)).Problem.Should().Be("Set the app up first.");
        (await signIns.Begin(spaceId, userId, "nowhere", Token)).Problem.Should().Be("This server does not offer that Git host.");
    }

    #endregion

    #region Personal Access Tokens

    [Fact]
    public async Task A_checked_token_offers_its_accounts_to_its_own_person_and_hands_the_token_to_no_one_else()
    {
        var signIns = SignIns();

        var look = await signIns.CheckToken(spaceId, userId, host.Kind, "  a-token-value\n", Token);

        look.Problem.Should().BeNull();
        look.Accounts.Should().ContainSingle().Which.Id.Should().Be("token:barn-works");
        host.TokensChecked.Should().Equal("a-token-value");
        signIns.Choice(spaceId, userId, look.AttemptId, "token:barn-works").Should().NotBeNull();
        signIns.ChosenToken(spaceId, userId, look.AttemptId).Should().Be("a-token-value");
        signIns.ChosenToken(spaceId, Guid.CreateVersion7(), look.AttemptId).Should().BeNull("another person cannot use it");
        signIns.ChosenToken(Guid.CreateVersion7(), userId, look.AttemptId).Should().BeNull("another space cannot use it");
        (await signIns.Check(spaceId, userId, look.AttemptId, Token)).State.Should().Be(GitSignInState.Done);
    }

    [Fact]
    public async Task A_token_is_forgotten_when_its_choice_runs_out_and_when_another_is_checked()
    {
        var signIns = SignIns();
        var first = await signIns.CheckToken(spaceId, userId, host.Kind, "first-token", Token);

        var second = await signIns.CheckToken(spaceId, userId, host.Kind, "second-token", Token);
        signIns.ChosenToken(spaceId, userId, first.AttemptId).Should().BeNull("checking another replaces the first");
        signIns.ChosenToken(spaceId, userId, second.AttemptId).Should().Be("second-token");
        time.Advance(GitSignIns.ChoiceLifetime);

        signIns.ChosenToken(spaceId, userId, second.AttemptId).Should().BeNull("the choice ran out");
    }

    [Fact]
    public async Task A_device_sign_in_holds_no_token()
    {
        var signIns = SignIns();
        var begun = await signIns.Begin(spaceId, userId, host.Kind, Token);
        host.Next = new GitSignInPoll(GitSignInState.Done, [new GitHostAccount("7", "barn-works", GitAccountKind.Organization)]);
        time.Advance(TimeSpan.FromSeconds(5));
        await signIns.Check(spaceId, userId, begun.AttemptId, Token);

        signIns.ChosenToken(spaceId, userId, begun.AttemptId).Should().BeNull();
    }

    [Theory]
    [InlineData("", "Paste a personal access token.")]
    [InlineData("   ", "Paste a personal access token.")]
    [InlineData("two words", "no spaces or line breaks")]
    public async Task A_token_that_cannot_be_one_is_refused_before_the_host_is_asked(string token, string sentence)
    {
        var look = await SignIns().CheckToken(spaceId, userId, host.Kind, token, Token);

        look.Problem.Should().Contain(sentence);
        host.TokensChecked.Should().BeEmpty();
    }

    [Fact]
    public async Task A_host_that_refuses_the_token_or_takes_none_says_so_without_repeating_it()
    {
        var signIns = SignIns();
        host.Refuse = true;

        var refused = await signIns.CheckToken(spaceId, userId, host.Kind, "a-token-value", Token);
        host.AcceptsTokens = false;
        var none = await signIns.CheckToken(spaceId, userId, host.Kind, "a-token-value", Token);

        refused.Problem.Should().Be("The host did not accept that token.").And.NotContain("a-token-value");
        none.Problem.Should().Contain("does not accept personal access tokens");
        (await signIns.CheckToken(spaceId, userId, "nowhere", "a-token-value", Token)).Problem.Should().Contain("does not accept");
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private GitSignIns SignIns() => new([host], time, NullLogger<GitSignIns>.Instance);

    #endregion

    #region Nested Types

    private sealed class ScriptedHost : IGitHost
    {
        #region Properties

        public string Kind => "scripted";

        public string DisplayName => "Scripted";

        public string GitHost => "git.example.test";

        public string? SetupProblem { get; set; }

        public Uri? InstallAddress => null;

        public bool AcceptsTokens { get; set; } = true;

        public bool Refuse { get; set; }

        public List<string> TokensChecked { get; } = [];

        public GitSignInPoll Next { get; set; } = GitSignInPoll.Waiting;

        public int Polls { get; private set; }

        #endregion

        #region Interface Implementations

        public Task<GitSignInStep> BeginSignIn(CancellationToken cancellationToken) =>
            Task.FromResult(new GitSignInStep(new Uri("https://git.example.test/device"), "ABCD-1234", "device", TimeSpan.FromSeconds(5), TimeSpan.FromMinutes(15)));

        public Task<GitSignInPoll> PollSignIn(string deviceCode, CancellationToken cancellationToken)
        {
            Polls++;
            return Task.FromResult(Next);
        }

        public Task<IReadOnlyList<GitHostAccount>> ListTokenAccounts(string token, CancellationToken cancellationToken)
        {
            TokensChecked.Add(token);
            return Refuse
                ? throw new GitHostException(GitHostFailure.Refused, "The host did not accept that token.")
                : Task.FromResult<IReadOnlyList<GitHostAccount>>([new(GitRules.TokenAccountId("barn-works"), "barn-works", GitAccountKind.Organization)]);
        }

        public Task<IReadOnlyList<GitRepository>> ListTokenRepositories(string token, string login, CancellationToken cancellationToken) =>
            Task.FromResult<IReadOnlyList<GitRepository>>([]);

        public Task<IReadOnlyList<GitRepository>> ListRepositories(string accountId, CancellationToken cancellationToken) =>
            Task.FromResult<IReadOnlyList<GitRepository>>([]);

        public Task<GitCredential> IssueCredential(GitCredentialRequest request, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        #endregion
    }

    #endregion
}
