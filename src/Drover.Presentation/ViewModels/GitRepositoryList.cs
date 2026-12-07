namespace Drover.Presentation.ViewModels;

/// <summary>
/// The repositories an account reaches, read from the host to check what a token can see. They are shown a page at a
/// time, filtered by what the person types. Nothing here can be changed: it is a view, not a choice.
/// </summary>
public sealed class GitRepositoryList(GitAccountResponse account)
{
    #region Properties

    public GitAccountResponse Account => account;

    /// <summary>Every repository read, or null until they are read.</summary>
    public IReadOnlyList<GitRepositoryResponse>? Repositories { get; private set; }

    public bool Loading { get; set; }

    /// <summary>Why the repositories could not be read, in the server's words.</summary>
    public string? Problem { get; set; }

    public string Filter { get; private set; } = string.Empty;

    /// <summary>The repositories whose names hold <see cref="Filter"/>; the window shows a page of them.</summary>
    public IReadOnlyList<GitRepositoryResponse> Matching { get; private set; } = [];

    public ListWindow<GitRepositoryResponse> Window { get; private set; } = NewWindow();

    public string Title => account.Label is { Length: > 0 } label
        ? $"What “{label}” ({account.Login}) reaches"
        : $"What the token for {account.Login} reaches";

    public string FindName => $"Find a repository in {account.Login}";

    public string CountWords => Repositories switch
    {
        null => string.Empty,
        { Count: 0 } => "This token reaches no repository in this account.",
        { Count: 1 } => "1 repository.",
        var all => $"{all.Count} repositories.",
    };

    public string EarlierWords => "Show earlier repositories";

    public string LaterWords => "Show more repositories";

    public string NoMatchWords => $"No repository name holds “{Filter}”.";

    #endregion

    #region Public Methods

    public void Show(IReadOnlyList<GitRepositoryResponse> repositories)
    {
        Repositories = [.. repositories.OrderBy(repository => repository.Name, StringComparer.OrdinalIgnoreCase)];
        Find(Filter);
    }

    /// <summary>Shows the repositories whose names hold the words, from the first.</summary>
    public void Find(string words)
    {
        Filter = words;
        var wanted = words.Trim();
        var all = Repositories ?? [];
        Matching = wanted.Length == 0
            ? all
            : [.. all.Where(repository => repository.Name.Contains(wanted, StringComparison.OrdinalIgnoreCase))];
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
