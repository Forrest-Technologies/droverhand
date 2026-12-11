namespace Drover.Connector;

/// <summary>
/// Turns the path a job names into the names below the folder a phone offers, or refuses it. It is text only: nothing
/// is looked up, so what a path may mean is decided here and the same on every phone. A path is relative to the
/// offered folder, written with <c>/</c>, and may begin with the folder's own name, which is how a listing shows it. It
/// is refused when it starts at the root of a file system, holds a backslash, a control character, an empty name,
/// or <c>..</c>, which is never resolved, so no path leads above the offered folder.
/// </summary>
public static class FolderTreePath
{
    #region Constants

    public const string BackslashSentence = "Separate the folders of a path with / on this phone.";

    public const string MalformedSentence = "That path is too long or holds characters a path cannot.";

    /// <summary>The longest name the server takes for a folder.</summary>
    public const int MaxNameCharacters = 64;

    public const string FallbackName = "Phone folder";

    #endregion

    #region Public Methods

    /// <summary>The names below the offered folder that <paramref name="path"/> means; none for the offered folder itself.</summary>
    public static IReadOnlyList<string> Names(string? path, string rootName)
    {
        RefuseMalformed(path);

        if (path!.StartsWith('/'))
        {
            throw new ConnectorRefusedException(FolderGuard.OutsideSentence);
        }

        List<string> names = [];

        foreach (var name in path.Split('/', StringSplitOptions.RemoveEmptyEntries).Where(name => name != "."))
        {
            if (name == "..")
            {
                throw new ConnectorRefusedException(FolderGuard.OutsideSentence);
            }

            if (string.IsNullOrWhiteSpace(name))
            {
                throw new ConnectorRefusedException(MalformedSentence);
            }

            names.Add(name);
        }

        if (names.Count > 0 && names[0] == rootName)
        {
            names.RemoveAt(0);
        }

        return names;
    }

    /// <summary>The path as a result shows it, which <see cref="Names"/> reads back to the same names.</summary>
    public static string Shown(string rootName, IReadOnlyList<string> names) => string.Join('/', [rootName, .. names]);

    /// <summary>
    /// The folder's name as it is reported: the system's name for it with control characters removed, cut to what the
    /// server takes, and <see cref="FallbackName"/> when nothing usable is left.
    /// </summary>
    public static string RootName(string? displayName)
    {
        var name = new string([.. (displayName ?? string.Empty).Where(character => !char.IsControl(character) && character != '/')]).Trim();
        name = name.Length > MaxNameCharacters ? name[..MaxNameCharacters].TrimEnd() : name;
        return name is "" or "." or ".." ? FallbackName : name;
    }

    #endregion

    #region Private Methods

    private static void RefuseMalformed(string? path)
    {
        if (string.IsNullOrWhiteSpace(path))
        {
            throw new ConnectorRefusedException("A path is needed.");
        }

        if (path.Length > ConnectorLimits.MaxPathCharacters || path.Any(char.IsControl))
        {
            throw new ConnectorRefusedException(MalformedSentence);
        }

        if (path.Contains('\\'))
        {
            throw new ConnectorRefusedException(BackslashSentence);
        }
    }

    #endregion
}
