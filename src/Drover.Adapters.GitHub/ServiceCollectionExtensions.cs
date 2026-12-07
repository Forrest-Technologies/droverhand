namespace Drover.Adapters.GitHub;

public static class ServiceCollectionExtensions
{
    #region Public Methods

    /// <summary>Registers GitHub as a git host and its client. Without an app configured, the host reports what is missing.</summary>
    public static IHttpClientBuilder AddGitHubHost(this IServiceCollection services, Action<GitHubOptions> configure)
    {
        services.AddOptions<GitHubOptions>().Configure(configure);
        services.AddSingleton<IGitHost, GitHubHost>();
        return services.AddHttpClient(GitHubHost.HttpClientName, client => client.Timeout = TimeSpan.FromSeconds(30));
    }

    #endregion
}
