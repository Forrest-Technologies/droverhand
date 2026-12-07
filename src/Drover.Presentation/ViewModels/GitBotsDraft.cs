namespace Drover.Presentation.ViewModels;

/// <summary>
/// The bots being chosen for one git account, while its sheet is open: every bot of the space, what each may do, and
/// the account's repositories once they are read. Saving sends the whole list.
/// </summary>
public sealed class GitBotsDraft(GitAccountResponse account, IReadOnlyList<BotSummary> bots)
{
    #region Properties

    public GitAccountResponse Account => account;

    public IReadOnlyList<GitBotChoice> Choices { get; } =
    [
        .. bots.Select(bot =>
        {
            var given = account.Bots.FirstOrDefault(access => access.BotId == bot.Id);
            return new GitBotChoice(bot.Id, bot.Name, given?.Access ?? GitBotChoice.None, given?.Repositories ?? [], account.UsesPersonalAccess);
        }),
    ];

    /// <summary>The account's repositories, or null until they are read.</summary>
    public IReadOnlyList<GitRepositoryResponse>? Repositories { get; private set; }

    public bool LoadingRepositories { get; set; }

    /// <summary>Why the repositories could not be read, in the server's words.</summary>
    public string? RepositoriesProblem { get; set; }

    public bool Saving { get; set; }

    public string? Problem { get; set; }

    /// <summary>True when a bot chooses its repositories and the list to choose from is not read yet.</summary>
    public bool NeedsRepositories => Repositories is null && Choices.Any(choice => choice.ChoosesRepositories);

    #endregion

    #region Public Methods

    public GitBotChoice? For(Guid botId) => Choices.FirstOrDefault(choice => choice.BotId == botId);

    public void Show(IReadOnlyList<GitRepositoryResponse> repositories)
    {
        Repositories = [.. repositories.OrderBy(repository => repository.Name, StringComparer.OrdinalIgnoreCase)];
        foreach (var choice in Choices)
        {
            choice.Find(choice.Filter, Repositories);
        }
    }

    /// <summary>A bot that chooses its repositories and has chosen none, which would read as every repository.</summary>
    public GitBotChoice? Missing() => Choices.FirstOrDefault(choice => choice.ChoosesRepositories && choice.Chosen.Count == 0);

    public SetGitAccessRequest ToRequest() => new(
    [
        .. Choices
            .Where(choice => choice.Access is not GitBotChoice.None)
            .Select(choice => new GitBotAccessRequest(
                choice.BotId,
                choice.Access,
                choice.Every ? [] : [.. choice.Chosen.Order(StringComparer.Ordinal)])),
    ]);

    #endregion
}

/// <summary>
/// What one bot may do with an account: no access, read, or write, to every repository or to the chosen ones. The
/// repositories to choose from are shown a page at a time, filtered by what the person types. For an account reached
/// with a personal access token the host cannot narrow anything, so the choice is only whether the bot uses it.
/// </summary>
public sealed class GitBotChoice(Guid botId, string botName, string access, IReadOnlyList<string> repositories, bool byToken = false)
{
    #region Private Fields

    public const string None = "none";

    public const string Read = "read";

    public const string Write = "write";

    #endregion

    #region Properties

    public static IReadOnlyList<SegmentOption<string>> Levels { get; } = [new(None, "None"), new(Read, "Read"), new(Write, "Write")];

    /// <summary>The choices for an account reached with a token: the bot uses it, with all the token allows, or it does not.</summary>
    public static IReadOnlyList<SegmentOption<string>> TokenLevels { get; } = [new(None, "None"), new(Write, "Uses the token")];

    public static IReadOnlyList<SegmentOption<string>> Reaches { get; } = [new("every", "Every repository"), new("chosen", "Chosen ones")];

    public Guid BotId => botId;

    public bool ByToken => byToken;

    /// <summary>The levels this bot's account offers.</summary>
    public IReadOnlyList<SegmentOption<string>> Options => byToken ? TokenLevels : Levels;

    public string BotName => botName;

    public string Access { get; set; } = access;

    /// <summary>True for every repository the account lets the server reach; false for the chosen ones.</summary>
    public bool Every { get; set; } = byToken || repositories.Count == 0;

    public HashSet<string> Chosen { get; } = [.. repositories];

    public string Filter { get; private set; } = string.Empty;

    /// <summary>The repositories whose names hold <see cref="Filter"/>; the window shows a page of them.</summary>
    public IReadOnlyList<GitRepositoryResponse> Matching { get; private set; } = [];

    public ListWindow<GitRepositoryResponse> Window { get; private set; } = NewWindow();

    public bool ChoosesRepositories => !byToken && Access is not None && !Every;

    public string LevelName => $"Git access for {BotName}";

    public string ReachName => $"Repositories {BotName} may use";

    public string FindName => $"Find a repository for {BotName}";

    public string Meaning => Access switch
    {
        Read => "May clone and pull.",
        Write when byToken => "Gets everything the token allows.",
        Write => "May clone, pull, and push.",
        _ => "Cannot use this account.",
    };

    public string ChosenWords => Chosen.Count switch
    {
        0 => "None chosen yet.",
        1 => "1 chosen.",
        var count => $"{count} chosen.",
    };

    public string EarlierWords => "Show earlier repositories";

    public string LaterWords => "Show more repositories";

    /// <summary>What a filter that matches nothing says.</summary>
    public string NoMatchWords => $"No repository name holds “{Filter}”.";

    #endregion

    #region Public Methods

    public static string RepositoryName(GitRepositoryResponse repository) =>
        repository.IsPrivate ? $"{repository.Name}, private" : repository.Name;

    /// <summary>
    /// Shows the repositories whose names hold the words, from the first: landing on the first item stands the page
    /// around it, half a page deep, and each step shows more.
    /// </summary>
    public void Find(string words, IReadOnlyList<GitRepositoryResponse> repositories)
    {
        Filter = words;
        var wanted = words.Trim();
        Matching = wanted.Length == 0
            ? repositories
            : [.. repositories.Where(repository => repository.Name.Contains(wanted, StringComparison.OrdinalIgnoreCase))];
        Window = NewWindow();
        Window.Show(Matching);
        if (Matching.Count > 0)
        {
            Window.Reach(Matching[0].Name);
        }
    }

    #endregion

    #region Private Methods

    private static ListWindow<GitRepositoryResponse> NewWindow() => new(repository => repository.Name) { Page = 60, Step = 30, Most = 90 };

    #endregion
}
