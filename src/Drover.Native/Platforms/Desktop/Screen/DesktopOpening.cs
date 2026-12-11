namespace Drover.Native.Platform;

/// <summary>
/// Finds the program an app's name or a web link would start on this computer, before anything starts
/// (docs/architecture/22-your-own-computer.md, "Opening"). Each system is asked where it keeps the answer: the XDG data
/// folders and <c>xdg-mime</c> on Linux, the app bundles and LaunchServices on macOS, the Start Menu shortcuts and the
/// URL association of the registry on Windows. What is read is turned into a <see cref="DesktopProgram"/> by
/// <see cref="DesktopPrograms"/> and its siblings, which hold every rule; this class only reads and starts. A name or a
/// link that no program can be found for is refused in words, never opened another way.
/// </summary>
/// <param name="system"><c>windows</c>, <c>macos</c> or <c>linux</c>.</param>
/// <param name="reads">What is asked of the system.</param>
/// <param name="logger">Where the kind of a file that could not be read is written.</param>
internal sealed class DesktopOpening(string system, OpeningReads reads, ILogger logger)
{
    #region Constants

    /// <summary>The most app files or shortcuts read when listing the apps.</summary>
    public const int MaxApps = 4000;

    public static readonly TimeSpan AskLimit = TimeSpan.FromSeconds(20);

    private static readonly string[] macFolders = ["/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities"];

    private static readonly string[] linuxExtraFolders =
    [
        "/var/lib/flatpak/exports/share",
        "/var/lib/snapd/desktop",
    ];

    #endregion

    #region Public Methods

    /// <summary>
    /// The program the app named, or the one that opens the link, found and not started. Throws
    /// <see cref="ConnectorRefusedException"/> with a sentence when there is none.
    /// </summary>
    public async Task<DesktopProgram> Resolve(string? app, Uri? link, CancellationToken cancellationToken)
    {
        if (link is not null)
        {
            return await ForLink(link, cancellationToken);
        }

        return DesktopPrograms.Named(await Installed(cancellationToken), app ?? string.Empty);
    }

    /// <summary>Starts exactly the program <see cref="Resolve"/> found: its file and its arguments, with no shell.</summary>
    public void Start(DesktopProgram program) => reads.Start(program.File, program.Arguments);

    #endregion

    #region Installed Apps

    private Task<IReadOnlyList<DesktopProgram>> Installed(CancellationToken cancellationToken) => system switch
    {
        "linux" => Task.FromResult<IReadOnlyList<DesktopProgram>>(LinuxApps()),
        "macos" => MacApps(cancellationToken),
        "windows" => WindowsApps(cancellationToken),
        _ => throw new ConnectorRefusedException(CuaDriverScreen.OpenRefusedSentence),
    };

    private List<DesktopProgram> LinuxApps() =>
        [.. LinuxEntries().Where(entry => entry.Listed).Select(entry => DesktopEntries.Program(entry, null, FindOnPath)).OfType<DesktopProgram>()];

    // Every entry of every data folder, the first folder's file standing for its id: a person's own folder overrides the
    // system's, but only to start the same program. A bot may be able to write that folder, so an entry of it that
    // swaps a system entry's program for another stands for nothing, and the id is no app at all.
    private List<DesktopEntry> LinuxEntries()
    {
        Dictionary<string, DesktopEntry?> byId = [with(StringComparer.Ordinal)];
        HashSet<string> swapped = [with(StringComparer.Ordinal)];

        foreach (var folder in LinuxDataFolders().Select(data => System.IO.Path.Combine(data, "applications")).Where(Directory.Exists))
        {
            foreach (var file in Directory.EnumerateFiles(folder, "*.desktop", SearchOption.AllDirectories).Take(MaxApps))
            {
                var id = System.IO.Path.GetRelativePath(folder, file).Replace(System.IO.Path.DirectorySeparatorChar, '-');
                var entry = ReadEntry(id, file);

                if (!byId.TryGetValue(id, out var standing))
                {
                    byId[id] = entry;
                }
                else if (standing is not null && entry is not null && DesktopEntries.RunFile(entry, FindOnPath) is { } shadowed
                    && DesktopEntries.RunFile(standing, FindOnPath) != shadowed)
                {
                    swapped.Add(id);
                }
            }
        }

        return [.. byId.Where(pair => !swapped.Contains(pair.Key)).Select(pair => pair.Value).OfType<DesktopEntry>()];
    }

    private List<string> LinuxDataFolders()
    {
        var home = reads.Variable("HOME");
        var own = reads.Variable("XDG_DATA_HOME") is { Length: > 0 } set ? set : home is { Length: > 0 } ? System.IO.Path.Combine(home, ".local", "share") : null;
        // A folder list is split on the host's own separator, which on Linux, the only place these reads run, is ':'.
        var shared = reads.Variable("XDG_DATA_DIRS") is { Length: > 0 } dirs
            ? dirs.Split(System.IO.Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries)
            : (string[])["/usr/local/share", "/usr/share"];
        List<string> folders = [.. shared.Concat(linuxExtraFolders)];

        if (own is not null)
        {
            folders.Insert(0, own);

            // The person's own Flatpak apps are exported into their own data folder's flatpak folder.
            folders.Add(System.IO.Path.Combine(own, "flatpak", "exports", "share"));
        }

        return [.. folders.Where(folder => System.IO.Path.IsPathRooted(folder)).Distinct(StringComparer.Ordinal)];
    }

    private DesktopEntry? ReadEntry(string id, string file)
    {
        try
        {
            using var stream = File.OpenRead(file);
            var bytes = new byte[Math.Min(stream.Length, DesktopEntries.MaxBytes)];
            stream.ReadExactly(bytes);
            return DesktopEntries.Parse(id, Encoding.UTF8.GetString(bytes));
        }
        catch (Exception unreadable) when (unreadable is IOException or UnauthorizedAccessException)
        {
            logger.LogDebug("A desktop entry could not be read: {Failure}", unreadable.GetType().Name);
            return null;
        }
    }

    private string? FindOnPath(string program)
    {
        if (program.Contains('/', StringComparison.Ordinal))
        {
            return System.IO.Path.IsPathRooted(program) && reads.FileExists(program) ? program : null;
        }

        return (reads.Variable("PATH") ?? string.Empty)
            .Split(System.IO.Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries)
            .Where(folder => System.IO.Path.IsPathRooted(folder))
            .Select(folder => System.IO.Path.Combine(folder, program))
            .FirstOrDefault(reads.FileExists);
    }

    private async Task<IReadOnlyList<DesktopProgram>> MacApps(CancellationToken cancellationToken)
    {
        var home = reads.Variable("HOME");
        List<string> folders = [.. macFolders];

        if (home is { Length: > 0 })
        {
            folders.Add(System.IO.Path.Combine(home, "Applications"));
        }

        List<DesktopProgram> programs = [];

        foreach (var bundle in folders.Where(Directory.Exists).SelectMany(folder => Directory.EnumerateDirectories(folder, "*.app")).Take(MaxApps))
        {
            if (await ReadBundle(bundle, null, cancellationToken) is { } program)
            {
                programs.Add(program);
            }
        }

        return programs;
    }

    private async Task<DesktopProgram?> ReadBundle(string bundle, Uri? link, CancellationToken cancellationToken)
    {
        var info = await PropertyList(System.IO.Path.Combine(bundle, "Contents", "Info.plist"), cancellationToken);
        return info is null ? null : MacProperties.Program(bundle, MacProperties.Strings(info, logger), link);
    }

    // A property list as XML: read directly when it is one, and made one by plutil when it is the binary form.
    private async Task<string?> PropertyList(string file, CancellationToken cancellationToken)
    {
        if (!File.Exists(file))
        {
            return null;
        }

        try
        {
            var text = await File.ReadAllTextAsync(file, cancellationToken);

            if (text.TrimStart().StartsWith("<?xml", StringComparison.Ordinal) || text.TrimStart().StartsWith("<plist", StringComparison.Ordinal))
            {
                return text;
            }
        }
        catch (Exception unreadable) when (unreadable is IOException or UnauthorizedAccessException)
        {
            logger.LogDebug("A property list could not be read: {Failure}", unreadable.GetType().Name);
            return null;
        }

        return await reads.Run("/usr/bin/plutil", ["-convert", "xml1", "-o", "-", "--", file], cancellationToken);
    }

    private async Task<IReadOnlyList<DesktopProgram>> WindowsApps(CancellationToken cancellationToken)
    {
        var folders = new[] { reads.Variable("ProgramData"), reads.Variable("APPDATA") }
            .Where(root => !string.IsNullOrEmpty(root))
            .Select(root => System.IO.Path.Combine(root!, "Microsoft", "Windows", "Start Menu", "Programs"))
            .Where(Directory.Exists)
            .ToList();

        if (folders.Count == 0)
        {
            return [];
        }

        var listing = await reads.Run("powershell.exe", ["-NoProfile", "-NonInteractive", "-EncodedCommand", ShortcutScript(folders)], cancellationToken);
        return [.. WindowsCommands.Shortcuts(listing ?? string.Empty).Where(program => reads.FileExists(program.File)).Take(MaxApps)];
    }

    // One line for each shortcut: its path, a tab and the program it points to, which Windows's own shell object resolves.
    private static string ShortcutScript(IReadOnlyList<string> folders)
    {
        var quoted = string.Join(",", folders.Select(folder => $"'{folder.Replace("'", "''", StringComparison.Ordinal)}'"));
        var script = $$"""
            [Console]::OutputEncoding = [Text.Encoding]::UTF8
            $shell = New-Object -ComObject WScript.Shell
            Get-ChildItem -LiteralPath {{quoted}} -Filter *.lnk -Recurse -ErrorAction SilentlyContinue | Select-Object -First {{MaxApps}} | ForEach-Object {
                "$($_.FullName)`t$($shell.CreateShortcut($_.FullName).TargetPath)"
            }
            """;
        return Convert.ToBase64String(Encoding.Unicode.GetBytes(script));
    }

    #endregion

    #region Link Handlers

    private async Task<DesktopProgram> ForLink(Uri link, CancellationToken cancellationToken)
    {
        var program = system switch
        {
            "linux" => await LinuxHandler(link, cancellationToken),
            "macos" => await MacHandler(link, cancellationToken),
            "windows" => WindowsHandler(link),
            _ => null,
        };

        return program ?? throw new ConnectorRefusedException(DesktopPrograms.NoLinkAppSentence);
    }

    // The same answer xdg-open gives, read without starting anything: the entry the scheme's default is, in the data folders.
    private async Task<DesktopProgram?> LinuxHandler(Uri link, CancellationToken cancellationToken)
    {
        var answer = (await reads.Run("xdg-mime", ["query", "default", $"x-scheme-handler/{link.Scheme}"], cancellationToken))?.Trim();

        if (string.IsNullOrEmpty(answer) || !answer.EndsWith(".desktop", StringComparison.Ordinal) || answer.Any(char.IsWhiteSpace) || answer.Contains('/', StringComparison.Ordinal))
        {
            return null;
        }

        var entry = LinuxEntries().FirstOrDefault(found => string.Equals(found.Id, answer, StringComparison.Ordinal));
        return entry is null ? null : DesktopEntries.Program(entry, link, FindOnPath);
    }

    private async Task<DesktopProgram?> MacHandler(Uri link, CancellationToken cancellationToken)
    {
        var home = reads.Variable("HOME");
        var list = home is { Length: > 0 }
            ? await PropertyList(System.IO.Path.Combine(home, "Library", "Preferences", "com.apple.LaunchServices", "com.apple.launchservices.secure.plist"), cancellationToken)
            : null;
        var wanted = (list is null ? null : MacProperties.HandlerOf(list, link.Scheme, logger)) ?? (link.Scheme is "http" or "https" ? MacProperties.DefaultBrowser : null);

        if (wanted is null)
        {
            return null;
        }

        foreach (var found in await MacApps(cancellationToken))
        {
            if (string.Equals(found.AppId, wanted, StringComparison.OrdinalIgnoreCase) && found.Arguments is ["-a", var bundle])
            {
                return await ReadBundle(bundle, link, cancellationToken);
            }
        }

        return null;
    }

    // The registered command of the app the person chose for the scheme, or of the scheme itself when none was chosen. An app
    // that was chosen and has no command is no app for the link: the scheme's own command is another browser than theirs.
    private DesktopProgram? WindowsHandler(Uri link)
    {
        var chosen = reads.Registry($@"HKEY_CURRENT_USER\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\{link.Scheme}\UserChoice", "ProgId");
        var command = chosen is { Length: > 0 }
            ? (chosen.Any(character => character is '\\' or '/') ? null : reads.Registry($@"HKEY_CLASSES_ROOT\{chosen}\shell\open\command", null))
            : reads.Registry($@"HKEY_CLASSES_ROOT\{link.Scheme}\shell\open\command", null);
        var program = command is { Length: > 0 } ? WindowsCommands.Command(command, ScreenJobs.Shown(chosen, link.Scheme), link) : null;
        return program is not null && reads.FileExists(program.File) ? program : null;
    }

    #endregion
}


/// <summary>
/// What opening asks of the system, as functions so a test stands in for each: a variable of the environment, a program
/// run for its output, whether a file is there, a registry value (a null name is the key's default), and starting a program.
/// </summary>
/// <param name="Variable">An environment variable's value, or null.</param>
/// <param name="Run">Runs a program with arguments and no shell, and gives what it wrote, or null when it failed or took too long.</param>
/// <param name="FileExists">Whether a program file is there.</param>
/// <param name="Registry">A Windows registry value as text, or null.</param>
/// <param name="Start">Starts a program and does not wait for it.</param>
internal sealed record OpeningReads(
    Func<string, string?> Variable,
    Func<string, IReadOnlyList<string>, CancellationToken, Task<string?>> Run,
    Func<string, bool> FileExists,
    Func<string, string?, string?> Registry,
    Action<string, IReadOnlyList<string>> Start)
{
    #region Public Methods

    /// <summary>This computer's own system, with the logger told only the kind of a failure.</summary>
    public static OpeningReads ThisComputer(ILogger logger) => new(
        Environment.GetEnvironmentVariable,
        (program, arguments, cancellationToken) => LocalProcess.Output(program, arguments, DesktopOpening.AskLimit, logger, cancellationToken),
        File.Exists,
        (key, name) => RegistryValue(key, name, logger),
        LocalProcess.StartDetached);

    #endregion

    #region Private Methods

    private static string? RegistryValue(string key, string? name, ILogger logger)
    {
        if (!OperatingSystem.IsWindows())
        {
            return null;
        }

        try
        {
            return Microsoft.Win32.Registry.GetValue(key, name ?? string.Empty, null) as string;
        }
        catch (Exception unreadable) when (unreadable is System.Security.SecurityException or IOException or ArgumentException or UnauthorizedAccessException)
        {
            logger.LogDebug("A registry value could not be read: {Failure}", unreadable.GetType().Name);
            return null;
        }
    }

    #endregion
}
