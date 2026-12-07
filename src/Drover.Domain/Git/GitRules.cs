namespace Drover.Domain.Git;

/// <summary>
/// What account names, repository names and access lists may be. Each check returns the sentence a person is told,
/// or null when the input is fine. The names matter beyond tidiness: they are written into the credential helper's
/// shell text, so only characters with no meaning to a shell are allowed.
/// </summary>
public static partial class GitRules
{
    #region Properties

    public const string LoginPattern = "^[a-z0-9](?:[a-z0-9-]{0,38})$";

    public const string RepositoryPattern = "^[a-z0-9._-]{1,100}$";

    public const string HostPattern = "^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$";

    public const int MaxLoginCharacters = 39;

    public const int MaxRepositoryCharacters = 100;

    /// <summary>The most repositories one bot may be given by name in one account. More than this is every repository.</summary>
    public const int MaxRepositories = 100;

    /// <summary>The most bots one account may be given to.</summary>
    public const int MaxBots = 200;

    /// <summary>The longest name a person may give a personal access token.</summary>
    public const int MaxLabelCharacters = 60;

    /// <summary>The longest personal access token accepted. Hosts issue them well under this.</summary>
    public const int MaxTokenCharacters = 255;

    /// <summary>The prefix of the id a token account has, which no app installation id can have.</summary>
    public const string TokenAccountPrefix = "token:";

    #endregion

    #region Public Methods

    /// <summary>The <see cref="GitHostAccount.Id"/> of a personal access token's account: the prefix and the lowercase login.</summary>
    public static string TokenAccountId(string login) => $"{TokenAccountPrefix}{login}";

    /// <summary>The sentence to tell a person when a pasted token cannot be one, or null when it may be.</summary>
    public static string? TokenProblem(string? token) => token switch
    {
        null or { Length: 0 } => "Paste a personal access token.",
        { Length: > MaxTokenCharacters } => "That is too long to be a personal access token.",
        _ when token.Any(character => char.IsWhiteSpace(character) || char.IsControl(character)) =>
            "A personal access token has no spaces or line breaks. Paste only the token.",
        _ => null,
    };

    /// <summary>The sentence to tell a person when a token's name cannot be used, or null when it may be. A name is optional and one line of plain text.</summary>
    public static string? LabelProblem(string? label) => label switch
    {
        null => null,
        { Length: > MaxLabelCharacters } => $"A token's name has at most {MaxLabelCharacters} characters.",
        _ when label.Any(char.IsControl) => "A token's name is one line of plain text.",
        _ => null,
    };

    public static bool IsLogin(string login) => ValidLogin().IsMatch(login);

    public static bool IsHost(string host) => ValidHost().IsMatch(host);

    public static string? RepositoriesProblem(IReadOnlyList<string> repositories)
    {
        if (repositories.Count > MaxRepositories)
        {
            return $"Choose at most {MaxRepositories} repositories, or give every repository.";
        }

        return repositories.FirstOrDefault(name => !ValidRepository().IsMatch(name)) is { } bad
            ? $"{bad} is not a repository name. Use the name without the owner, such as website."
            : null;
    }

    /// <summary>A repository name as stored: trimmed, lowercased, without a trailing <c>.git</c>.</summary>
    public static string NormalizeRepository(string name)
    {
        var trimmed = name.Trim().ToLowerInvariant();
        return trimmed.EndsWith(".git", StringComparison.Ordinal) ? trimmed[..^4] : trimmed;
    }

    #endregion

    #region Private Methods

    [GeneratedRegex(LoginPattern, RegexOptions.CultureInvariant)]
    private static partial Regex ValidLogin();

    [GeneratedRegex(RepositoryPattern, RegexOptions.CultureInvariant)]
    private static partial Regex ValidRepository();

    [GeneratedRegex(HostPattern, RegexOptions.CultureInvariant)]
    private static partial Regex ValidHost();

    #endregion
}
