namespace Drover.Server.Git;

public static class GitServiceExtensions
{
    #region Constants

    public const string KeySetting = $"{GitHubOptions.Section}:PrivateKey";

    public const string KeyFileSetting = $"{GitHubOptions.Section}:PrivateKeyFile";

    #endregion

    #region Public Methods

    /// <summary>
    /// Registers the git hosts this server offers. GitHub is always offered: without the operator's app it reports
    /// what is missing, so the setup screen can say so. The app's private key is read from
    /// <c>Drover:Git:GitHub:PrivateKey</c>, or from the file <c>Drover:Git:GitHub:PrivateKeyFile</c> names (a
    /// container secret), and held only in the adapter's options in memory.
    /// </summary>
    public static IServiceCollection AddDroverGit(this IServiceCollection services, IConfiguration configuration)
    {
        var section = configuration.GetSection(GitHubOptions.Section);
        var key = ReadKey(configuration);
        services.AddGitHubHost(options =>
        {
            options.ClientId = section["ClientId"]?.Trim() ?? string.Empty;
            options.ClientSecret = section["ClientSecret"]?.Trim() ?? string.Empty;
            options.AppSlug = section["AppSlug"]?.Trim() ?? string.Empty;
            options.PrivateKey = key;
            options.WebAddress = Address(section, "WebAddress") ?? options.WebAddress;
            options.ApiAddress = Address(section, "ApiAddress") ?? options.ApiAddress;
            options.GitHost = section["GitHost"] is { Length: > 0 } host ? host.Trim().ToLowerInvariant() : options.GitHost;
        });
        return services;
    }

    #endregion

    #region Private Methods

    private static string ReadKey(IConfiguration configuration)
    {
        var value = configuration[KeySetting];
        var path = configuration[KeyFileSetting];

        return (string.IsNullOrWhiteSpace(value), string.IsNullOrWhiteSpace(path)) switch
        {
            (true, true) => string.Empty,
            (false, false) => throw new InvalidOperationException(
                $"Both {KeySetting} and {KeyFileSetting} are set. Give the GitHub app's private key one way only."),
            // A key set through an environment file is often one line with \n where the PEM's line breaks were.
            (false, true) => value!.Trim().Replace("\\n", "\n", StringComparison.Ordinal),
            (true, false) => File.Exists(path)
                ? File.ReadAllText(path!).Trim()
                : throw new InvalidOperationException($"{KeyFileSetting} must name a readable file holding the GitHub app's private key."),
        };
    }

    private static Uri? Address(IConfigurationSection section, string name) =>
        section[name] is { Length: > 0 } text
            ? Uri.TryCreate(text.EndsWith('/') ? text : $"{text}/", UriKind.Absolute, out var address) && address.Scheme == Uri.UriSchemeHttps
                ? address
                : throw new InvalidOperationException($"{GitHubOptions.Section}:{name} must be an https address.")
            : null;

    #endregion
}
