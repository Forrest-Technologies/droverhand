namespace Drover.Native.Platform;

/// <summary>
/// A program a name or a link would start on a desktop, resolved before anything starts: what the person calls it, what
/// the system calls it (<see cref="ScreenLimits.Identity"/> reads it), and exactly what is run, a program file and its
/// arguments, with no shell and no name left to look up again. The checks of the app rules are made on
/// <see cref="AppId"/> and the launch is of <see cref="File"/> with <see cref="Arguments"/> and nothing else, so what
/// was checked is what runs.
/// </summary>
/// <param name="Name">The app's name as the system shows it.</param>
/// <param name="AppId">What the system calls the app: a bundle identifier on macOS, the program file's name elsewhere.</param>
/// <param name="File">The program that is started, by its full path.</param>
/// <param name="Arguments">What it is started with, one argument each.</param>
/// <param name="Link">The web link among the arguments, or null when the app starts with none.</param>
internal sealed record DesktopProgram(string Name, string AppId, string File, IReadOnlyList<string> Arguments, string? Link = null)
{
    /// <summary>Other names the system shows for the same app, which a name given to <c>local.open</c> may be.</summary>
    public IReadOnlyList<string> Aliases { get; init; } = [];
}


/// <summary>
/// Reads what a system keeps about its programs, as text and never from the system itself, so every rule is tested on
/// a Linux machine. Each system's own part is its own type: desktop entries (Linux), property lists (macOS) and
/// shortcut lists with command lines (Windows). What is read is data: nothing in it is followed but the program it
/// names, and a file that is not as its format says is no program at all.
/// </summary>
internal static class DesktopPrograms
{
    #region Constants

    /// <summary>The most names a refusal lists when several apps fit.</summary>
    public const int MaxNamesListed = 8;

    public const string NotAnAppSentence = "This computer cannot say which program that would start, so a bot cannot open it.";

    public const string NoLinkAppSentence = "This computer has no app set to open web links.";

    #endregion

    #region Public Methods

    /// <summary>
    /// The one program <paramref name="name"/> means among those a computer can start: by the name whole and in any case
    /// first, then by the start of it, then by any part of it. Two programs that fit as well as each other are never
    /// picked between: the bot is told both names. Throws <see cref="ConnectorRefusedException"/> when none or several fit.
    /// </summary>
    public static DesktopProgram Named(IReadOnlyList<DesktopProgram> programs, string name)
    {
        var wanted = name.Trim();
        var shown = ScreenJobs.Shown(wanted, "that app");

        if (wanted.Length > 0)
        {
            foreach (var fits in (Func<string, bool>[])[
                label => string.Equals(label, wanted, StringComparison.OrdinalIgnoreCase),
                label => label.StartsWith(wanted, StringComparison.OrdinalIgnoreCase),
                label => label.Contains(wanted, StringComparison.OrdinalIgnoreCase)])
            {
                List<DesktopProgram> found = [.. programs
                    .Where(program => program.Aliases.Prepend(program.Name).Any(label => fits(label.Trim())))
                    .DistinctBy(program => $"{program.File}\n{string.Join('\n', program.Arguments)}", StringComparer.Ordinal)];

                if (found.Count == 1)
                {
                    return found[0];
                }

                if (found.Count > 1)
                {
                    var names = string.Join(", ", found.Take(MaxNamesListed).Select(program => ScreenJobs.Shown(program.Name, program.AppId)));
                    throw new ConnectorRefusedException($"Several apps fit {shown}: {names}. Give one of those names whole.");
                }
            }
        }

        throw new ConnectorRefusedException($"No app on this computer is called {shown}. Name it as the system shows it.");
    }

    /// <summary>The name of a program file with no folder, in either system's way of writing one, and no <c>.exe</c> ending.</summary>
    public static string ProgramName(string file)
    {
        var name = file[(file.LastIndexOfAny(['/', '\\']) + 1)..];
        return name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ? name[..^4] : name;
    }

    #endregion
}


/// <summary>
/// Linux: the desktop entries of the XDG data folders, the one place a Linux desktop keeps which program an app's name
/// or a link's scheme means (Desktop Entry Specification).
/// </summary>
internal static class DesktopEntries
{
    #region Constants

    /// <summary>The most bytes of a desktop entry that are read.</summary>
    public const int MaxBytes = 64 * 1024;

    /// <summary>Programs that start another program, which is the next word that is no option and no <c>NAME=value</c>.</summary>
    private static readonly HashSet<string> wrappers =
        [with(StringComparer.Ordinal), "env", "setsid", "nohup", "systemd-run", "nice", "timeout"];

    /// <summary>Programs that start another app, named in their arguments: the entry's own id is what the app is called then.</summary>
    private static readonly HashSet<string> launchers =
        [with(StringComparer.Ordinal), "flatpak", "snap", "gio", "gtk-launch", "gtk4-launch", "xdg-open"];

    /// <summary>The options of a wrapper that take the word after them, which is not the program.</summary>
    private static readonly HashSet<string> optionsWithValue =
        [with(StringComparer.Ordinal), "-u", "--unset", "-C", "--chdir", "-S", "--split-string"];

    #endregion

    #region Public Methods

    /// <summary>
    /// The entry in a desktop file's text, or null when it is not an application's. Only the <c>Desktop Entry</c> group is
    /// read, and only the keys that say what is started and whether the entry is to be listed.
    /// </summary>
    public static DesktopEntry? Parse(string id, string text)
    {
        Dictionary<string, string> keys = [with(StringComparer.Ordinal)];
        var inEntry = false;

        foreach (var line in text.Split('\n').Select(line => line.Trim()))
        {
            if (line.StartsWith('['))
            {
                inEntry = line == "[Desktop Entry]";
                continue;
            }

            var equals = line.IndexOf('=', StringComparison.Ordinal);

            if (!inEntry || line.StartsWith('#') || equals <= 0)
            {
                continue;
            }

            keys.TryAdd(line[..equals].Trim(), Unescaped(line[(equals + 1)..].Trim()));
        }

        return keys.GetValueOrDefault("Type") == "Application"
            && keys.GetValueOrDefault("Name") is { Length: > 0 } name
            && keys.GetValueOrDefault("Exec") is { Length: > 0 } exec
            ? new DesktopEntry(id, name, exec, keys.GetValueOrDefault("TryExec"))
            {
                Listed = keys.GetValueOrDefault("NoDisplay") != "true" && keys.GetValueOrDefault("Hidden") != "true",
                Deleted = keys.GetValueOrDefault("Hidden") == "true",
                InTerminal = keys.GetValueOrDefault("Terminal") == "true",
                TerminalEmulator = (keys.GetValueOrDefault("Categories") ?? string.Empty)
                    .Split(';')
                    .Any(category => string.Equals(category.Trim(), "TerminalEmulator", StringComparison.OrdinalIgnoreCase)),
            }
            : null;
    }

    /// <summary>
    /// What the entry starts, with the link in the place its <c>Exec</c> line gives one (<c>%u</c> or <c>%U</c>), or null
    /// when it starts nothing a bot may be told of: a program the computer does not have, an app that runs in a
    /// terminal (or a terminal emulator), a shell or a script interpreter however it is started, or, with a link, an app
    /// whose line takes none. <paramref name="find"/> gives a program's full
    /// path from its name, or null.
    /// </summary>
    public static DesktopProgram? Program(DesktopEntry entry, Uri? link, Func<string, string?> find)
    {
        if (entry.Deleted || entry.InTerminal || entry.TerminalEmulator || (entry.TryExec is { Length: > 0 } tried && find(tried) is null))
        {
            return null;
        }

        var words = Words(entry.Exec);

        if (words.Count == 0 || words[0].Contains('%', StringComparison.Ordinal) || find(words[0]) is not { } file)
        {
            return null;
        }

        if (Run(words, find) is not { } run || RunsAnything(run, words))
        {
            return null;
        }

        var (arguments, takesLink) = Expanded(words.Skip(1), entry.Name, link);

        if (link is not null && !takesLink)
        {
            return null;
        }

        var appId = launchers.Contains(run) ? entry.Id.Replace(".desktop", string.Empty, StringComparison.Ordinal) : run;
        return new DesktopProgram(entry.Name, appId, file, arguments, link?.AbsoluteUri);
    }

    /// <summary>
    /// The program file an entry's line runs once wrappers such as <c>env</c> and <c>setsid</c> are taken away, or null
    /// when it cannot be told. Two entries of one id run the same program when this is the same.
    /// </summary>
    public static string? RunFile(DesktopEntry entry, Func<string, string?> find)
    {
        var words = Words(entry.Exec);
        return words.Count == 0 ? null : Unwrapped(words, find);
    }

    /// <summary>
    /// An <c>Exec</c> line as words: double quotes group, a backslash inside them takes the next character as it is,
    /// and white space outside them parts words.
    /// </summary>
    public static List<string> Words(string exec)
    {
        List<string> words = [];
        var word = new StringBuilder();
        var started = false;
        var quoted = false;

        for (var at = 0; at < exec.Length; at++)
        {
            var character = exec[at];

            if (quoted && character == '\\' && at + 1 < exec.Length)
            {
                word.Append(exec[++at]);
            }
            else if (character == '"')
            {
                (quoted, started) = (!quoted, true);
            }
            else if (!quoted && char.IsWhiteSpace(character))
            {
                if (started)
                {
                    words.Add(word.ToString());
                    word.Clear();
                    started = false;
                }
            }
            else
            {
                word.Append(character);
                started = true;
            }
        }

        if (started)
        {
            words.Add(word.ToString());
        }

        return words;
    }

    #endregion

    #region Private Methods

    // The name of the program that runs: the line's first word, or, behind a wrapper, the word it starts.
    private static string? Run(List<string> words, Func<string, string?> find) =>
        Unwrapped(words, find) is { } file ? DesktopPrograms.ProgramName(file).ToLowerInvariant() : null;

    private static string? Unwrapped(List<string> words, Func<string, string?> find)
    {
        var at = 0;

        while (at < words.Count)
        {
            if (find(words[at]) is not { } file)
            {
                return null;
            }

            if (!wrappers.Contains(DesktopPrograms.ProgramName(file)))
            {
                return file;
            }

            at = AfterOptions(words, at + 1, DesktopPrograms.ProgramName(file) == "env");
        }

        return null;
    }

    // Where the wrapped program is: past the options, and past the NAME=value words of env. A word that is not the
    // program is found to be none, which refuses the entry, so a misread never lets a program through.
    private static int AfterOptions(List<string> words, int at, bool assignments)
    {
        while (at < words.Count)
        {
            var word = words[at];

            if (word == "--")
            {
                return at + 1;
            }

            if (optionsWithValue.Contains(word))
            {
                at += 2;
            }
            else if (word.StartsWith('-') || (assignments && word.Contains('=', StringComparison.Ordinal) && !word.StartsWith('/')))
            {
                at++;
            }
            else
            {
                return at;
            }
        }

        return at;
    }

    // A program that runs what it is given, started plain or through a launcher's own option for it.
    private static bool RunsAnything(string run, List<string> words) =>
        ScreenLimits.RunsCode(run)
        || (launchers.Contains(run) && words.Any(word =>
            word == "--shell"
            || (word.StartsWith("--command=", StringComparison.Ordinal) && ScreenLimits.RunsCode(word["--command=".Length..]))));

    // The arguments after the program, each field code replaced: the link where one is taken (and an argument that
    // holds one is left out when there is none), the app's name for %c, and nothing for the codes that stand for files.
    private static (List<string> Arguments, bool TakesLink) Expanded(IEnumerable<string> words, string name, Uri? link)
    {
        List<string> arguments = [];
        var takesLink = false;

        foreach (var word in words)
        {
            var hasLink = word.Contains("%u", StringComparison.Ordinal) || word.Contains("%U", StringComparison.Ordinal);
            takesLink |= hasLink;

            if (hasLink && link is null)
            {
                continue;
            }

            var expanded = Fields(word, name, link);

            if (expanded.Length > 0)
            {
                arguments.Add(expanded);
            }
        }

        return (arguments, takesLink);
    }

    private static string Fields(string word, string name, Uri? link)
    {
        var expanded = new StringBuilder();

        for (var at = 0; at < word.Length; at++)
        {
            if (word[at] != '%' || at + 1 == word.Length)
            {
                expanded.Append(word[at]);
                continue;
            }

            expanded.Append(word[++at] switch
            {
                '%' => "%",
                'u' or 'U' => link?.AbsoluteUri,
                'c' => name,
                _ => null,
            });
        }

        return expanded.ToString();
    }

    // The escapes a desktop file allows in a string: \s a space, \n, \t, \r, and \\ a backslash.
    private static string Unescaped(string value)
    {
        if (!value.Contains('\\', StringComparison.Ordinal))
        {
            return value;
        }

        var text = new StringBuilder(value.Length);

        for (var at = 0; at < value.Length; at++)
        {
            if (value[at] != '\\' || at + 1 == value.Length)
            {
                text.Append(value[at]);
                continue;
            }

            text.Append(value[++at] switch
            {
                's' => ' ',
                'n' => '\n',
                't' => '\t',
                'r' => '\r',
                var other => other,
            });
        }

        return text.ToString();
    }

    #endregion
}


/// <summary>A desktop entry: its file's id (<c>firefox.desktop</c>), its name, and the line that starts it.</summary>
internal sealed record DesktopEntry(string Id, string Name, string Exec, string? TryExec)
{
    /// <summary>False for an entry that asks not to be shown in menus. A default handler of a link often asks so.</summary>
    public bool Listed { get; init; }

    /// <summary>True for an entry that was removed by a later folder's file (<c>Hidden=true</c>).</summary>
    public bool Deleted { get; init; }

    /// <summary>True for an app that runs inside a terminal, which would start the terminal.</summary>
    public bool InTerminal { get; init; }

    /// <summary>True for an entry whose categories say it is a terminal emulator, which gives a bot a shell whatever it is called.</summary>
    public bool TerminalEmulator { get; init; }
}


/// <summary>
/// macOS: the property lists of app bundles and of LaunchServices. A list is read as XML, which <c>plutil</c> makes of
/// the binary form; what is read of it is plain text for the keys named here and nothing else.
/// </summary>
internal static class MacProperties
{
    #region Constants

    /// <summary>The app macOS opens a link with until the person chooses another.</summary>
    public const string DefaultBrowser = "com.apple.Safari";

    /// <summary>The program that starts an app by the app's own path.</summary>
    public const string OpenProgram = "/usr/bin/open";

    #endregion

    #region Public Methods

    /// <summary>The text values at the top of a property list, by key, or none for a list that is not XML.</summary>
    public static Dictionary<string, string> Strings(string xml, ILogger logger)
    {
        Dictionary<string, string> strings = [with(StringComparer.Ordinal)];

        foreach (var (key, value) in Pairs(Dictionary(xml, logger)))
        {
            if (value.Name.LocalName == "string")
            {
                strings.TryAdd(key, value.Value);
            }
        }

        return strings;
    }

    /// <summary>
    /// The bundle identifier of the app LaunchServices opens links of <paramref name="scheme"/> with, or null when the
    /// person has chosen none: <see cref="DefaultBrowser"/> is then the answer for the web, and is left to the caller.
    /// </summary>
    public static string? HandlerOf(string xml, string scheme, ILogger logger)
    {
        var handlers = Pairs(Dictionary(xml, logger)).FirstOrDefault(pair => pair.Key == "LSHandlers").Value;

        if (handlers is null || handlers.Name.LocalName != "array")
        {
            return null;
        }

        foreach (var handler in handlers.Elements().Where(element => element.Name.LocalName == "dict"))
        {
            var strings = Pairs(handler).Where(pair => pair.Value.Name.LocalName == "string").ToDictionary(pair => pair.Key, pair => pair.Value.Value, StringComparer.Ordinal);

            if (string.Equals(strings.GetValueOrDefault("LSHandlerURLScheme"), scheme, StringComparison.OrdinalIgnoreCase)
                && (strings.GetValueOrDefault("LSHandlerRoleAll") ?? strings.GetValueOrDefault("LSHandlerRoleViewer")) is { Length: > 0 } bundle
                && bundle != "-")
            {
                return bundle;
            }
        }

        return null;
    }

    /// <summary>
    /// The program for an app bundle, or null for one that is not an app: no identifier, or a package type that is not
    /// <c>APPL</c>. It is started by the bundle's own path through <c>open</c>, never by its name or its identifier, so no other
    /// app of the same name can answer.
    /// </summary>
    public static DesktopProgram? Program(string bundleFolder, IReadOnlyDictionary<string, string> info, Uri? link)
    {
        var folderName = bundleFolder.TrimEnd('/')[(bundleFolder.TrimEnd('/').LastIndexOf('/') + 1)..];
        var called = folderName.EndsWith(".app", StringComparison.OrdinalIgnoreCase) ? folderName[..^4] : folderName;

        if (info.GetValueOrDefault("CFBundleIdentifier") is not { Length: > 0 } identifier
            || (info.TryGetValue("CFBundlePackageType", out var kind) && kind != "APPL"))
        {
            return null;
        }

        List<string> names = [.. new[] { info.GetValueOrDefault("CFBundleDisplayName"), info.GetValueOrDefault("CFBundleName"), called }
            .OfType<string>()
            .Where(name => name.Length > 0)
            .Distinct(StringComparer.Ordinal)];
        List<string> arguments = ["-a", bundleFolder];

        if (link is not null)
        {
            arguments.Add(link.AbsoluteUri);
        }

        return names.Count == 0 ? null : new DesktopProgram(names[0], identifier, OpenProgram, arguments, link?.AbsoluteUri) { Aliases = names };
    }

    #endregion

    #region Private Methods

    private static System.Xml.Linq.XElement? Dictionary(string xml, ILogger logger)
    {
        try
        {
            using var reader = System.Xml.XmlReader.Create(
                new StringReader(xml),
                new System.Xml.XmlReaderSettings { DtdProcessing = System.Xml.DtdProcessing.Ignore, XmlResolver = null });
            return System.Xml.Linq.XDocument.Load(reader).Root?.Elements().FirstOrDefault(element => element.Name.LocalName == "dict");
        }
        catch (System.Xml.XmlException unreadable)
        {
            logger.LogDebug("A property list is not XML: {Failure}", unreadable.GetType().Name);
            return null;
        }
    }

    // A dict's children come as a key and then its value.
    private static List<KeyValuePair<string, System.Xml.Linq.XElement>> Pairs(System.Xml.Linq.XElement? dictionary)
    {
        List<KeyValuePair<string, System.Xml.Linq.XElement>> pairs = [];
        var children = dictionary?.Elements().ToList() ?? [];

        for (var at = 0; at + 1 < children.Count; at += 2)
        {
            if (children[at].Name.LocalName == "key")
            {
                pairs.Add(new(children[at].Value, children[at + 1]));
            }
        }

        return pairs;
    }

    #endregion
}


/// <summary>
/// Windows: the program behind a Start Menu shortcut, and the command a URL scheme's registered app is started with.
/// </summary>
internal static class WindowsCommands
{
    #region Public Methods

    /// <summary>
    /// The shortcuts a listing names, each as a line of the shortcut's file name and the program it points to, parted by a
    /// tab. A line with no target is a shortcut to something that is not a program file, such as a Store app, and is left out,
    /// as is one to a shell or script interpreter (<c>python.exe</c>, <c>node.exe</c>), which runs whatever it is given.
    /// </summary>
    public static List<DesktopProgram> Shortcuts(string listing)
    {
        List<DesktopProgram> programs = [];

        foreach (var line in listing.Split('\n', StringSplitOptions.RemoveEmptyEntries).Select(line => line.TrimEnd('\r')))
        {
            var parts = line.Split('\t');

            if (parts is [var shortcut, var target]
                && target.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)
                && !DesktopPrograms.ProgramName(target).StartsWith("unins", StringComparison.OrdinalIgnoreCase)
                && !ScreenLimits.RunsCode(target)
                && NameOfShortcut(shortcut) is { Length: > 0 } name)
            {
                programs.Add(new DesktopProgram(name, DesktopPrograms.ProgramName(target), target, []));
            }
        }

        return programs;
    }

    /// <summary>
    /// The program and arguments in a registered command line, with the link where it asks for one (<c>%1</c>, <c>%L</c>
    /// or <c>%l</c>). A command that holds none gets the link as its last argument, as Windows would give it to the app. Null
    /// for a line that names no program file.
    /// </summary>
    public static DesktopProgram? Command(string commandLine, string name, Uri link)
    {
        var words = Split(commandLine);

        if (words.Count == 0 || !words[0].EndsWith(".exe", StringComparison.OrdinalIgnoreCase) || ScreenLimits.RunsCode(words[0]))
        {
            return null;
        }

        var placed = false;
        List<string> arguments = [];

        foreach (var word in words.Skip(1))
        {
            if (word is "%*")
            {
                continue;
            }

            var replaced = word.Replace("%1", link.AbsoluteUri, StringComparison.Ordinal)
                .Replace("%L", link.AbsoluteUri, StringComparison.Ordinal)
                .Replace("%l", link.AbsoluteUri, StringComparison.Ordinal);
            placed |= replaced != word;
            arguments.Add(replaced);
        }

        if (!placed)
        {
            arguments.Add(link.AbsoluteUri);
        }

        return new DesktopProgram(name, DesktopPrograms.ProgramName(words[0]), words[0], arguments, link.AbsoluteUri);
    }

    #endregion

    #region Private Methods

    private static string NameOfShortcut(string path)
    {
        var file = path[(path.LastIndexOfAny(['/', '\\']) + 1)..];
        return file.EndsWith(".lnk", StringComparison.OrdinalIgnoreCase) ? file[..^4] : file;
    }

    // Windows's own rule for a command line: double quotes group and are not kept, and white space outside them parts words.
    private static List<string> Split(string commandLine)
    {
        List<string> words = [];
        var word = new StringBuilder();
        var started = false;
        var quoted = false;

        foreach (var character in commandLine)
        {
            if (character == '"')
            {
                (quoted, started) = (!quoted, true);
            }
            else if (!quoted && char.IsWhiteSpace(character))
            {
                if (started)
                {
                    words.Add(word.ToString());
                    word.Clear();
                    started = false;
                }
            }
            else
            {
                word.Append(character);
                started = true;
            }
        }

        if (started)
        {
            words.Add(word.ToString());
        }

        return words;
    }

    #endregion
}
