namespace Drover.Connector;

/// <summary>
/// Decides, on the person's own computer, whether a path a job names is inside a folder the person offered. Every path
/// is resolved to the real path the file system would open (links, junctions, short names and letter case as the file
/// system resolves them) and compared with each offered folder's real path on a separator boundary, so the server
/// cannot widen what a job reaches. The connector's own configuration folder is never reachable.
/// </summary>
public sealed class FolderGuard
{
    #region Private Fields

    private readonly List<(ConnectorFolderItem Folder, string Real)> offered = [];

    private readonly string? configReal;

    #endregion

    #region Constants

    public const string OutsideSentence = "That path is outside the folders offered on this computer.";

    public const string ConfigSentence = "That path is inside the connector's own settings, which no job can reach.";

    private const int MaxLinkHops = 40;

    private static readonly string[] reservedNames =
    [
        "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    ];

    #endregion

    #region Constructors

    /// <summary>
    /// A guard over <paramref name="folders"/>. Throws <see cref="ConnectorRefusedException"/> when a folder does not exist, is
    /// the root of a file system, or holds the connector's own settings in <paramref name="configFolder"/>.
    /// </summary>
    public FolderGuard(IEnumerable<ConnectorFolderItem> folders, string? configFolder)
    {
        configReal = configFolder is null ? null : RealPath(Path.GetFullPath(configFolder));

        foreach (var folder in folders)
        {
            var real = RealPath(Path.GetFullPath(folder.Path));

            if (!Directory.Exists(real))
            {
                throw new ConnectorRefusedException($"The folder {folder.Path} does not exist.");
            }

            if (Path.GetPathRoot(real) is { } root && Same(Trimmed(root), real))
            {
                throw new ConnectorRefusedException("The root of a drive cannot be offered. Offer a folder inside it.");
            }

            if (configReal is not null && IsInside(real, configReal))
            {
                throw new ConnectorRefusedException("That folder holds the connector's own settings, so it cannot be offered.");
            }

            offered.Add((folder with { Path = real }, real));
        }
    }

    #endregion

    #region Properties

    public IReadOnlyList<ConnectorFolderItem> Folders => [.. offered.Select(entry => entry.Folder)];

    #endregion

    #region Public Methods

    /// <summary>
    /// The real path of <paramref name="path"/>, relative paths taken from <paramref name="baseFolder"/> or the first
    /// offered folder. Throws <see cref="ConnectorRefusedException"/> when it is outside every offered folder, inside the
    /// connector's settings, or, for <paramref name="write"/>, a link.
    /// </summary>
    public string Resolve(string path, bool write = false, string? baseFolder = null)
    {
        RefuseMalformed(path);
        var start = baseFolder ?? FirstFolder();
        var full = Path.IsPathRooted(path) ? Path.GetFullPath(path) : Path.GetFullPath(path, start);
        var real = RealPath(full);

        if (configReal is not null && IsInside(real, configReal))
        {
            throw new ConnectorRefusedException(ConfigSentence);
        }

        if (!offered.Any(entry => IsInside(real, entry.Real)))
        {
            throw new ConnectorRefusedException(OutsideSentence);
        }

        if (write && new FileInfo(full).LinkTarget is not null)
        {
            throw new ConnectorRefusedException("That path is a link. Write to the file it points to instead.");
        }

        return real;
    }

    /// <summary>
    /// The folder a command runs in: an offered folder's name, a path inside one, or the first offered folder.
    /// </summary>
    public string ResolveFolder(string? folder)
    {
        if (string.IsNullOrWhiteSpace(folder))
        {
            return FirstFolder();
        }

        foreach (var entry in offered.Where(entry => string.Equals(entry.Folder.Name, folder, StringComparison.Ordinal)))
        {
            return entry.Real;
        }

        var real = Resolve(folder);
        return Directory.Exists(real) ? real : throw new ConnectorRefusedException($"There is no folder at {folder}.");
    }

    #endregion

    #region Path Resolution

    private string FirstFolder() =>
        offered.Count > 0 ? offered[0].Real : throw new ConnectorRefusedException("No folder is offered on this computer.");

    /// <summary>
    /// The path the file system would open: every existing part resolved through links and junctions and spelled as
    /// the file system spells it. Parts that do not exist yet are kept as written.
    /// </summary>
    internal static string RealPath(string full)
    {
        var hops = 0;
        return Resolve(full, ref hops);
    }

    private static string Resolve(string full, ref int hops)
    {
        var root = Path.GetPathRoot(full) ?? throw new ConnectorRefusedException(OutsideSentence);
        var parts = full[root.Length..].Split(Separators, StringSplitOptions.RemoveEmptyEntries);
        var current = root;

        for (var index = 0; index < parts.Length; index++)
        {
            var part = parts[index];

            if (part == ".")
            {
                continue;
            }

            if (part == "..")
            {
                current = Path.GetDirectoryName(Trimmed(current)) ?? root;
                continue;
            }

            var candidate = Path.Combine(current, Spelled(current, part));
            var info = new FileInfo(candidate);

            if (info.Exists || Directory.Exists(candidate))
            {
                var link = info.Exists ? info.LinkTarget : new DirectoryInfo(candidate).LinkTarget;

                if (link is not null)
                {
                    if (++hops > MaxLinkHops)
                    {
                        throw new ConnectorRefusedException("That path goes through too many links.");
                    }

                    var target = Path.IsPathRooted(link) ? link : Path.GetFullPath(link, current);
                    var rest = string.Join(Path.DirectorySeparatorChar, parts[(index + 1)..]);
                    return Resolve(rest.Length == 0 ? Path.GetFullPath(target) : Path.GetFullPath(Path.Combine(target, rest)), ref hops);
                }
            }

            current = candidate;
        }

        return current;
    }

    /// <summary>
    /// <paramref name="part"/> as the file system spells it inside <paramref name="folder"/>: on a file system that
    /// ignores case, or for a Windows short name, the entry's own name. Unchanged when it does not exist.
    /// </summary>
    private static string Spelled(string folder, string part)
    {
        if (part.IndexOfAny(['*', '?']) >= 0 || !Directory.Exists(folder))
        {
            return part;
        }

        // A folder the person's account cannot list keeps the part as written.
        var options = new EnumerationOptions
        {
            MatchType = MatchType.Simple,
            MatchCasing = MatchCasing.PlatformDefault,
            AttributesToSkip = 0,
            IgnoreInaccessible = true,
        };
        var found = Directory.EnumerateFileSystemEntries(folder, part, options).Take(2).ToList();
        return found is [var only] ? Path.GetFileName(only) : part;
    }

    #endregion

    #region Checks

    private static char[] Separators =>
        Path.DirectorySeparatorChar == Path.AltDirectorySeparatorChar
            ? [Path.DirectorySeparatorChar]
            : [Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar];

    private static void RefuseMalformed(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
        {
            throw new ConnectorRefusedException("A path is needed.");
        }

        if (path.Length > ConnectorLimits.MaxPathCharacters || path.Any(char.IsControl))
        {
            throw new ConnectorRefusedException("That path is too long or holds characters a path cannot.");
        }

        if (OperatingSystem.IsWindows())
        {
            RefuseWindowsForms(path);
        }
    }

    /// <summary>UNC, device and long-prefix paths, drive-relative paths, streams and reserved device names.</summary>
    private static void RefuseWindowsForms(string path)
    {
        var normalized = path.Replace('/', '\\');

        if (normalized.StartsWith(@"\\", StringComparison.Ordinal))
        {
            throw new ConnectorRefusedException("Network, device and long-prefix paths cannot be used here.");
        }

        if (normalized.Length >= 2 && normalized[1] == ':' && (normalized.Length == 2 || normalized[2] != '\\'))
        {
            throw new ConnectorRefusedException("A path that names a drive must be the full path, like C:\\folder\\file.");
        }

        if (normalized.IndexOf(':', normalized.Length >= 2 && normalized[1] == ':' ? 2 : 0) >= 0)
        {
            throw new ConnectorRefusedException("A path cannot name a stream of a file.");
        }

        foreach (var part in normalized.Split('\\', StringSplitOptions.RemoveEmptyEntries))
        {
            var stem = part.Split('.')[0].TrimEnd(' ');

            if (reservedNames.Contains(stem, StringComparer.OrdinalIgnoreCase))
            {
                throw new ConnectorRefusedException($"{part} is a name Windows keeps for a device.");
            }
        }
    }

    private static bool IsInside(string path, string folder)
    {
        var trimmedFolder = Trimmed(folder);
        return Same(path, trimmedFolder)
            || (path.Length > trimmedFolder.Length
                && path.StartsWith(trimmedFolder, StringComparison.Ordinal)
                && (path[trimmedFolder.Length] == Path.DirectorySeparatorChar || trimmedFolder.EndsWith(Path.DirectorySeparatorChar)));
    }

    private static bool Same(string left, string right) => string.Equals(Trimmed(left), Trimmed(right), StringComparison.Ordinal);

    private static string Trimmed(string path) =>
        path.Length > (Path.GetPathRoot(path)?.Length ?? 0) ? path.TrimEnd(Path.DirectorySeparatorChar) : path;

    #endregion
}
