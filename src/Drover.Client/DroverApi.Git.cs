namespace Drover.Client;

/// <summary>
/// Git setup: sign in at a git host, or paste a personal access token, connect the accounts found, and choose which
/// bots may use each. Only <see cref="CheckGitToken"/> sends a token; no call receives one. The server allows these calls to a space's owners and admins, except what one bot is given,
/// which members may read.
/// </summary>
public sealed partial class DroverApi
{
    #region Git

    public Task<GitOverview> GetGitOverview(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<GitOverview>($"{Space(spaceId)}/git", cancellationToken);

    public Task<GitSignInStarted> StartGitSignIn(Guid spaceId, StartGitSignInRequest request, CancellationToken cancellationToken = default) =>
        Post<GitSignInStarted>($"{Space(spaceId)}/git/sign-in", request, cancellationToken);

    public Task<GitSignInProgress> CheckGitSignIn(Guid spaceId, Guid attemptId, CancellationToken cancellationToken = default) =>
        Get<GitSignInProgress>($"{Space(spaceId)}/git/sign-in/{attemptId}", cancellationToken);

    public Task<GitTokenChecked> CheckGitToken(Guid spaceId, CheckGitTokenRequest request, CancellationToken cancellationToken = default) =>
        Post<GitTokenChecked>($"{Space(spaceId)}/git/token", request, cancellationToken);

    public Task<GitAccountResponse> ConnectGitAccount(Guid spaceId, ConnectGitAccountRequest request, CancellationToken cancellationToken = default) =>
        Post<GitAccountResponse>($"{Space(spaceId)}/git/accounts", request, cancellationToken);

    public Task DisconnectGitAccount(Guid spaceId, Guid accountId, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Delete, $"{Space(spaceId)}/git/accounts/{accountId}", cancellationToken);

    public Task<GitAccountResponse> SetGitAccess(Guid spaceId, Guid accountId, SetGitAccessRequest request, CancellationToken cancellationToken = default) =>
        Send<GitAccountResponse>(HttpMethod.Put, $"{Space(spaceId)}/git/accounts/{accountId}/access", request, cancellationToken);

    public Task<List<GitRepositoryResponse>> ListGitRepositories(Guid spaceId, Guid accountId, CancellationToken cancellationToken = default) =>
        Get<List<GitRepositoryResponse>>($"{Space(spaceId)}/git/accounts/{accountId}/repositories", cancellationToken);

    public Task<List<BotGitAccessResponse>> ListBotGitAccess(Guid spaceId, Guid botId, CancellationToken cancellationToken = default) =>
        Get<List<BotGitAccessResponse>>($"{Space(spaceId)}/bots/{botId}/git", cancellationToken);

    #endregion
}
