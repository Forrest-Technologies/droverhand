namespace Drover.Server.Git;

/// <summary>
/// Git setup for a space: sign in at a host, connect the accounts found, and choose which bots may use each, with
/// which repositories and whether they may write. Owners and admins manage it; a member may read what one bot is
/// given. A route takes a personal access token only to check it; none returns a token or a sign-in's device code. Routes that ask a host open no transaction while they
/// wait.
/// </summary>
public static class GitEndpoints
{
    #region Private Fields

    // Two hundred bots with a hundred repository names each is the largest valid change.
    private const long MaxAccessBytes = 4 * 1024 * 1024;

    private const long MaxSmallBytes = 4 * 1024;

    #endregion

    #region Public Methods

    public static IEndpointRouteBuilder MapGitEndpoints(this RouteGroupBuilder space)
    {
        var scoped = space.MapGroup("/git").AddEndpointFilter<TenantScopeFilter>().RequireSpaceRole(MembershipRole.Admin);
        scoped.MapGet("/", Overview).WithName("GetGitOverview");
        scoped.MapPost("/accounts", Connect).WithBodyLimit(MaxSmallBytes).WithName("ConnectGitAccount");
        scoped.MapDelete("/accounts/{accountId:guid}", Disconnect).WithName("DisconnectGitAccount");
        scoped.MapPut("/accounts/{accountId:guid}/access", SetAccess).WithBodyLimit(MaxAccessBytes).WithName("SetGitAccess");

        var calling = space.MapGroup("/git").RequireSpaceRole(MembershipRole.Admin);
        calling.MapPost("/sign-in", StartSignIn).WithBodyLimit(MaxSmallBytes).WithName("StartGitSignIn");
        calling.MapGet("/sign-in/{attemptId:guid}", CheckSignIn).WithName("CheckGitSignIn");
        calling.MapPost("/token", CheckToken).WithBodyLimit(MaxSmallBytes).WithName("CheckGitToken");
        calling.MapGet("/accounts/{accountId:guid}/repositories", Repositories).WithName("ListGitRepositories");

        space.MapGet("/bots/{botId:guid}/git", AccessForBot)
            .AddEndpointFilter<TenantScopeFilter>()
            .WithName("ListBotGitAccess")
            .WithSummary("The git accounts a bot may use, with its repositories and access level. Never a credential.");
        return space;
    }

    #endregion

    #region Endpoints

    private static async Task<Ok<GitOverview>> Overview(HttpContext context, GitAccountService git) =>
        TypedResults.Ok(await git.Overview(context.RequestAborted));

    private static async Task<Results<Ok<GitSignInStarted>, ProblemHttpResult>> StartSignIn(
        StartGitSignInRequest request,
        HttpContext context,
        GitSignIns signIns)
    {
        var access = context.GetSpaceAccess();
        var begun = await signIns.Begin(access.SpaceId, access.UserId, request.Host ?? string.Empty, context.RequestAborted);

        return begun.Address is { } address && begun.UserCode is { } userCode
            ? TypedResults.Ok(new GitSignInStarted(begun.AttemptId, address.AbsoluteUri, userCode, begun.ExpiresAt, (int)begun.Interval.TotalSeconds))
            : TypedResults.Problem(title: begun.Problem, statusCode: StatusCodes.Status400BadRequest);
    }

    private static async Task<Results<Ok<GitSignInProgress>, NotFound>> CheckSignIn(
        Guid attemptId,
        HttpContext context,
        GitSignIns signIns,
        RunScopes scopes)
    {
        var access = context.GetSpaceAccess();
        var look = await signIns.Check(access.SpaceId, access.UserId, attemptId, context.RequestAborted);

        if (look.State is not { } state)
        {
            return TypedResults.NotFound();
        }

        var connected = look.Accounts.Count == 0 || look.HostKind is not { } hostKind
            ? []
            : await scopes.For(access.SpaceId, access.UserId).Transact(
                services => services.GetRequiredService<GitAccountService>().ConnectedIds(hostKind, access.UserId, context.RequestAborted),
                context.RequestAborted);
        return TypedResults.Ok(new GitSignInProgress(
            state.ToWireName(),
            [.. look.Accounts.Select(account => new GitSignInAccount(account.Id, account.Login, account.Kind.ToWireName(), connected.Contains(account.Id)))],
            look.Problem));
    }

    private static async Task<Results<Ok<GitTokenChecked>, ProblemHttpResult>> CheckToken(
        CheckGitTokenRequest request,
        HttpContext context,
        GitSignIns signIns,
        RunScopes scopes)
    {
        var access = context.GetSpaceAccess();
        var hostKind = request.Host ?? string.Empty;
        var look = await signIns.CheckToken(access.SpaceId, access.UserId, hostKind, request.Token, context.RequestAborted);

        if (look.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        var connected = await scopes.For(access.SpaceId, access.UserId).Transact(
            services => services.GetRequiredService<GitAccountService>().ConnectedIds(hostKind, access.UserId, context.RequestAborted),
            context.RequestAborted);
        return TypedResults.Ok(new GitTokenChecked(
            look.AttemptId,
            [.. look.Accounts.Select(account => new GitSignInAccount(account.Id, account.Login, account.Kind.ToWireName(), connected.Contains(account.Id)))]));
    }

    private static async Task<Results<Created<GitAccountResponse>, ProblemHttpResult>> Connect(
        ConnectGitAccountRequest request,
        HttpContext context,
        GitAccountService git)
    {
        var access = context.GetSpaceAccess();
        var change = await git.Connect(access.SpaceId, access.UserId, request, context.RequestAborted);

        return change.Account is { } account
            ? TypedResults.Created($"/api/spaces/{access.SpaceId}/git/accounts/{account.Id}", account)
            : TypedResults.Problem(title: change.Problem, statusCode: StatusCodes.Status400BadRequest);
    }

    private static async Task<Results<NoContent, NotFound, ProblemHttpResult>> Disconnect(Guid accountId, HttpContext context, GitAccountService git) =>
        await git.Disconnect(accountId, context.GetSpaceAccess().UserId, context.RequestAborted) switch
        {
            GitDisconnected.Done => TypedResults.NoContent(),
            GitDisconnected.NotYours => TypedResults.Problem(title: GitWords.NotYours, statusCode: StatusCodes.Status403Forbidden),
            _ => TypedResults.NotFound(),
        };

    private static async Task<Results<Ok<GitAccountResponse>, NotFound, ProblemHttpResult>> SetAccess(
        Guid accountId,
        SetGitAccessRequest request,
        HttpContext context,
        GitAccountService git)
    {
        var change = await git.SetAccess(accountId, request, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Account is { } account)
        {
            return TypedResults.Ok(account);
        }

        return change.Problem is null
            ? TypedResults.NotFound()
            : TypedResults.Problem(title: change.Problem, statusCode: StatusCodes.Status400BadRequest);
    }

    private static async Task<Results<Ok<List<GitRepositoryResponse>>, NotFound, ProblemHttpResult>> Repositories(
        Guid accountId,
        HttpContext context,
        GitHostAccess git,
        RunScopes scopes)
    {
        var access = context.GetSpaceAccess();

        try
        {
            return await git.ListRepositories(scopes.For(access.SpaceId, access.UserId), accountId, context.RequestAborted) is { } repositories
                ? TypedResults.Ok(repositories.Select(repository => new GitRepositoryResponse(repository.Name, repository.IsPrivate)).ToList())
                : TypedResults.NotFound();
        }
        catch (GitHostException failure)
        {
            return TypedResults.Problem(
                title: failure.Message,
                statusCode: failure.Failure is GitHostFailure.Unavailable ? StatusCodes.Status503ServiceUnavailable : StatusCodes.Status502BadGateway);
        }
    }

    private static async Task<Results<Ok<List<BotGitAccessResponse>>, NotFound>> AccessForBot(Guid botId, HttpContext context, GitAccountService git) =>
        await git.AccessForBot(botId, context.RequestAborted) is { } access
            ? TypedResults.Ok(access)
            : TypedResults.NotFound();

    #endregion
}
