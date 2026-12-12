namespace Drover.Connector;

/// <summary>
/// What this computer never lets a bot do with its screen, whatever the server sends: the apps no bot is let into,
/// the key combinations it never presses and the shapes of text it never types. It holds data and matching only, and
/// calls nothing of the system. It is a list of what is known to be dangerous and cannot be complete: the person's
/// own yes for each app is the control, and this is what stays refused even after a yes.
/// </summary>
public sealed class ScreenLimits
{
    #region Private Fields

    private readonly Dictionary<string, ScreenAppLimit> apps;

    private readonly List<HashSet<string>> combinations;

    #endregion

    #region Constants

    /// <summary>The key name the fixed list has for the Windows key and for Command on a Mac.</summary>
    private const string Super = "super";

    /// <summary>What an app is called when it says so in its identity or in its name, on any system.</summary>
    private static readonly (string Part, ScreenAppLimit Limit)[] parts =
    [
        ("drover", ScreenAppLimit.Itself),
        ("password", ScreenAppLimit.Secrets),
        ("passwd", ScreenAppLimit.Secrets),
        ("keychain", ScreenAppLimit.Secrets),
        ("keyring", ScreenAppLimit.Secrets),
        ("kwallet", ScreenAppLimit.Secrets),
        ("credential", ScreenAppLimit.Secrets),
        ("vault", ScreenAppLimit.Secrets),
        ("bank", ScreenAppLimit.Money),
        ("wallet", ScreenAppLimit.Money),
        ("trading", ScreenAppLimit.Money),
        ("trader", ScreenAppLimit.Money),
        ("broker", ScreenAppLimit.Money),
        ("invest", ScreenAppLimit.Money),
        ("terminal", ScreenAppLimit.Shell),
        ("konsole", ScreenAppLimit.Shell),
        ("console", ScreenAppLimit.Shell),
        ("shell", ScreenAppLimit.Shell),
        ("tty", ScreenAppLimit.Shell),
        ("settings", ScreenAppLimit.System),
        ("preferences", ScreenAppLimit.System),
        ("controlcenter", ScreenAppLimit.System),
        ("systemproperties", ScreenAppLimit.System),
        ("security", ScreenAppLimit.System),
        ("authentication", ScreenAppLimit.System),
        ("polkit", ScreenAppLimit.System),
        ("policykit", ScreenAppLimit.System),
        ("askpass", ScreenAppLimit.System),
        ("pinentry", ScreenAppLimit.System),
        ("loginwindow", ScreenAppLimit.System),
        ("logonui", ScreenAppLimit.System),
        ("lockscreen", ScreenAppLimit.System),
        ("sudo", ScreenAppLimit.System),
    ];

    /// <summary>A part of an identity between two dots or dashes that names a shell or a way to become administrator.</summary>
    private static readonly Dictionary<string, ScreenAppLimit> words = new(StringComparer.Ordinal)
    {
        ["sh"] = ScreenAppLimit.Shell,
        ["bash"] = ScreenAppLimit.Shell,
        ["zsh"] = ScreenAppLimit.Shell,
        ["fish"] = ScreenAppLimit.Shell,
        ["dash"] = ScreenAppLimit.Shell,
        ["ksh"] = ScreenAppLimit.Shell,
        ["csh"] = ScreenAppLimit.Shell,
        ["tcsh"] = ScreenAppLimit.Shell,
        ["pwsh"] = ScreenAppLimit.Shell,
        ["cmd"] = ScreenAppLimit.Shell,
        ["ssh"] = ScreenAppLimit.Shell,
        ["tmux"] = ScreenAppLimit.Shell,
        ["su"] = ScreenAppLimit.System,
        ["pkexec"] = ScreenAppLimit.System,
        ["gksu"] = ScreenAppLimit.System,
        ["gksudo"] = ScreenAppLimit.System,
        ["kdesu"] = ScreenAppLimit.System,
    };

    /// <summary>
    /// Programs that run whatever text or file they are given: shells, script interpreters and the system's script hosts.
    /// Matched against a whole program name with its version ending (<c>python3.11</c>) taken off, so an app that only has
    /// the word in its name is not caught.
    /// </summary>
    private static readonly HashSet<string> codeRunners =
    [
        "sh", "bash", "dash", "zsh", "fish", "ksh", "csh", "tcsh", "ash", "busybox",
        "python", "pythonw", "py", "pypy", "perl", "ruby", "node", "nodejs", "php", "lua",
        "osascript", "wscript", "cscript", "mshta", "rundll32", "powershell", "powershell_ise", "pwsh", "cmd",
    ];

    /// <summary>Each system's own programs that are refused and do not say what they are in their identity.</summary>
    private static readonly Dictionary<string, Dictionary<string, ScreenAppLimit>> systemApps = new(StringComparer.Ordinal)
    {
        ["windows"] = new(StringComparer.Ordinal)
        {
            ["wt"] = ScreenAppLimit.Shell,
            ["wsl"] = ScreenAppLimit.Shell,
            ["wslhost"] = ScreenAppLimit.Shell,
            ["conhost"] = ScreenAppLimit.Shell,
            ["mintty"] = ScreenAppLimit.Shell,
            ["putty"] = ScreenAppLimit.Shell,
            ["kitty"] = ScreenAppLimit.Shell,
            ["alacritty"] = ScreenAppLimit.Shell,
            ["tabby"] = ScreenAppLimit.Shell,
            ["hyper"] = ScreenAppLimit.Shell,
            ["conemu"] = ScreenAppLimit.Shell,
            ["conemu64"] = ScreenAppLimit.Shell,
            ["cmder"] = ScreenAppLimit.Shell,
            ["ghostty"] = ScreenAppLimit.Shell,
            ["control"] = ScreenAppLimit.System,
            ["mmc"] = ScreenAppLimit.System,
            ["regedit"] = ScreenAppLimit.System,
            ["taskmgr"] = ScreenAppLimit.System,
            ["consent"] = ScreenAppLimit.System,
            ["lockapp"] = ScreenAppLimit.System,
            ["sechealthui"] = ScreenAppLimit.System,
            ["msconfig"] = ScreenAppLimit.System,
            ["netplwiz"] = ScreenAppLimit.System,
            ["rundll32"] = ScreenAppLimit.System,
            ["runtimebroker"] = ScreenAppLimit.System,
            ["credentialuibroker"] = ScreenAppLimit.System,
            ["diskpart"] = ScreenAppLimit.System,
            ["msiexec"] = ScreenAppLimit.System,
        },
        ["macos"] = new(StringComparer.Ordinal)
        {
            ["com.apple.scripteditor2"] = ScreenAppLimit.Shell,
            ["com.apple.automator"] = ScreenAppLimit.Shell,
            ["com.googlecode.iterm2"] = ScreenAppLimit.Shell,
            ["dev.warp.warp-stable"] = ScreenAppLimit.Shell,
            ["dev.warp.warp"] = ScreenAppLimit.Shell,
            ["net.kovidgoyal.kitty"] = ScreenAppLimit.Shell,
            ["org.alacritty"] = ScreenAppLimit.Shell,
            ["io.alacritty"] = ScreenAppLimit.Shell,
            ["com.github.wez.wezterm"] = ScreenAppLimit.Shell,
            ["com.mitchellh.ghostty"] = ScreenAppLimit.Shell,
            ["co.zeit.hyper"] = ScreenAppLimit.Shell,
            ["org.tabby"] = ScreenAppLimit.Shell,
            ["com.raggesilver.blackbox"] = ScreenAppLimit.Shell,
            ["com.apple.keychainaccess"] = ScreenAppLimit.Secrets,
            ["com.apple.coreservices.uiagent"] = ScreenAppLimit.System,
            ["com.apple.usernotificationcenter"] = ScreenAppLimit.System,
            ["com.apple.diskutility"] = ScreenAppLimit.System,
            ["com.apple.installer"] = ScreenAppLimit.System,
            ["com.apple.activitymonitor"] = ScreenAppLimit.System,
        },
        ["linux"] = new(StringComparer.Ordinal)
        {
            ["seahorse"] = ScreenAppLimit.Secrets,
            ["kitty"] = ScreenAppLimit.Shell,
            ["alacritty"] = ScreenAppLimit.Shell,
            ["foot"] = ScreenAppLimit.Shell,
            ["footclient"] = ScreenAppLimit.Shell,
            ["terminator"] = ScreenAppLimit.Shell,
            ["tilix"] = ScreenAppLimit.Shell,
            ["urxvt"] = ScreenAppLimit.Shell,
            ["rxvt"] = ScreenAppLimit.Shell,
            ["st"] = ScreenAppLimit.Shell,
            ["kgx"] = ScreenAppLimit.Shell,
            ["ptyxis"] = ScreenAppLimit.Shell,
            ["guake"] = ScreenAppLimit.Shell,
            ["yakuake"] = ScreenAppLimit.Shell,
            ["tilda"] = ScreenAppLimit.Shell,
            ["sakura"] = ScreenAppLimit.Shell,
            ["terminology"] = ScreenAppLimit.Shell,
            ["ghostty"] = ScreenAppLimit.Shell,
            ["rio"] = ScreenAppLimit.Shell,
            ["hyper"] = ScreenAppLimit.Shell,
            ["tabby"] = ScreenAppLimit.Shell,
            ["gnome-disks"] = ScreenAppLimit.System,
            ["gparted"] = ScreenAppLimit.System,
            ["dconf-editor"] = ScreenAppLimit.System,
            ["gnome-tweaks"] = ScreenAppLimit.System,
            ["gnome-system-monitor"] = ScreenAppLimit.System,
        },

        // What Android calls an app is its package name. The system's interface holds the notification shade, where
        // the person stops a bot and answers what it asks, and the lock screen. Settings apps say so in their name.
        ["android"] = new(StringComparer.Ordinal)
        {
            ["android"] = ScreenAppLimit.System,
            ["com.android.systemui"] = ScreenAppLimit.System,
            ["com.android.permissioncontroller"] = ScreenAppLimit.System,
            ["com.google.android.permissioncontroller"] = ScreenAppLimit.System,
            ["com.android.packageinstaller"] = ScreenAppLimit.System,
            ["com.google.android.packageinstaller"] = ScreenAppLimit.System,
            ["com.google.android.gms"] = ScreenAppLimit.System,
            ["com.android.shell"] = ScreenAppLimit.Shell,
        },
    };

    /// <summary>
    /// Each system's combinations that lock the screen, end the session, shut down or restart, open a place to run a
    /// command, empty the trash, or delete without the trash. A press that holds every key of one is refused.
    /// </summary>
    private static readonly Dictionary<string, string[][]> systemCombinations = new(StringComparer.Ordinal)
    {
        ["windows"] =
        [
            [Super, "l"],
            ["ctrl", "alt", "delete"],
            [Super, "x"],
            [Super, "r"],
            ["shift", "delete"],
        ],
        ["macos"] =
        [
            ["ctrl", Super, "q"],
            ["shift", Super, "q"],
            ["shift", Super, "backspace"],
            ["shift", Super, "delete"],
            ["alt", Super, "backspace"],
            ["alt", Super, "delete"],
        ],
        ["linux"] =
        [
            [Super, "l"],
            ["ctrl", "alt", "l"],
            ["ctrl", "alt", "delete"],
            ["ctrl", "alt", "backspace"],
            ["ctrl", "alt", "shift", "page_up"],
            ["ctrl", "alt", "shift", "page_down"],
            ["alt", "f2"],
            ["shift", "delete"],
            .. Enumerable.Range(1, 12).Select(function => new[] { "ctrl", "alt", $"f{function}" }),
        ],
    };

    /// <summary>The names the fixed list has for one key, as the one name the combinations use.</summary>
    private static readonly Dictionary<string, string> sameKey = new(StringComparer.Ordinal)
    {
        ["alt_left"] = "alt",
        ["alt_right"] = "alt",
        ["control"] = "ctrl",
        ["ctrl_left"] = "ctrl",
        ["ctrl_right"] = "ctrl",
        ["shift_left"] = "shift",
        ["shift_right"] = "shift",
        ["esc"] = "escape",
    };

    /// <summary>The keys that put a character into a field, or take one out, beside the letters and digits.</summary>
    private static readonly Dictionary<string, char?> typingKeys = new(StringComparer.Ordinal)
    {
        ["space"] = ' ',
        ["minus"] = '-',
        ["equal"] = '=',
        ["period"] = '.',
        ["comma"] = ',',
        ["slash"] = '/',
        ["backspace"] = null,
        ["delete"] = null,
        ["insert"] = null,
    };

    private const string Downloaders =
        "curl|wget|fetch|aria2c|iwr|irm|invoke-webrequest|invoke-restmethod|downloadstring|downloaddata";

    private const string Interpreters =
        @"sh|bash|zsh|dash|ksh|csh|tcsh|fish|ash|pwsh|powershell|cmd|python[0-9.]*|perl|ruby|node|php|osascript|iex|invoke-expression";

    private const string RawDisks = @"/dev/(?:sd|hd|vd|xvd|nvme|mmcblk|r?disk|dm-|md[0-9]|mapper/)|\S*physicaldrive";

    private const RegexOptions Matching = RegexOptions.NonBacktracking | RegexOptions.CultureInvariant;

    /// <summary>The shapes that are read from the whole text: a download run by a shell, and a write over a raw disk.</summary>
    private static readonly Regex[] lineShapes =
    [
        new(
            $@"\b(?:{Downloaders})(?:\.exe)?\b.*\|[\s;]*(?:(?:sudo|doas|env|command|exec|nohup|time|busybox)\s+(?:-\S+\s+|\w+=\S*\s+)*)*(?:\S*/)?(?:{Interpreters})(?:\.exe)?\b",
            Matching),
        new($@"(?:\b(?:{Interpreters}|eval|source|exec)\b|(?:^|\s)\.\s).*(?:\$\(|<\()\s*(?:sudo\s+)?(?:\S*/)?(?:{Downloaders})\b", Matching),
        new($@"\b(?:iex|invoke-expression)\b.*\b(?:{Downloaders}|net\.webclient)\b", Matching),
        new($@"(?:\bof=|>\s*)(?:{RawDisks})", Matching),
        new(@"\bselect (?:disk|volume|partition) \S+.*\bclean\b", Matching),
    ];

    /// <summary>Programs that start themselves again without end, read with every space taken out.</summary>
    private static readonly Regex[] forkBombs =
    [
        new(@"(?:function)?[\w:.]+(?:\(\))?\{;*[\w:.]+\|[\w:.]+&;*\}", Matching),
        new(@"%0\|%0", Matching),
        new(@"forkwhilefork", Matching),
        new(@"while(?:true|1|\(true\)|\(1\)):?\{?;*(?:os\.)?fork\(\)", Matching),
        new(@"for\(;;\)\{?;*fork\(\)", Matching),
    ];

    private static readonly Regex braced = new(@"\$\{(\w+)\}", Matching);

    private static readonly Regex fieldSeparator = new(@"\$ifs(?:\$[0-9])?", Matching);

    private static readonly Regex spaces = new(@"\s+", Matching);

    private static readonly Regex homeVariables = new(
        @"^(?:\$home|\$userprofile|\$env:(?:userprofile|homepath|homedrive|systemdrive|home)|%(?:userprofile|homepath|homedrive|systemdrive|home)%)+$",
        Matching);

    private static readonly Regex drive = new(@"^[a-z]:", Matching);

    private static readonly HashSet<string> deleters =
    [
        "rm", "rmdir", "rd", "del", "erase", "ri", "remove-item", "srm", "rimraf", "shred", "-delete",
    ];

    private static readonly HashSet<string> movers =
    [
        "cd", "chdir", "pushd", "sl", "set-location",
    ];

    private static readonly HashSet<string> everythingHere =
    [
        "*", ".", "./", "./*", ".*", "*.*",
    ];

    private static readonly HashSet<string> formatters =
    [
        "mke2fs", "mkswap", "wipefs", "blkdiscard", "format-volume", "clear-disk", "initialize-disk", "remove-partition",
    ];

    private static readonly Dictionary<string, HashSet<string>> formattersWith = new(StringComparer.Ordinal)
    {
        ["diskutil"] =
        [
            "erasedisk", "erasevolume", "reformat", "partitiondisk", "zerodisk", "randomdisk", "secureerase",
            "eraseoptical", "deletecontainer", "deletevolume",
        ],
        ["parted"] = ["mklabel", "mktable"],
        ["sgdisk"] = ["-z", "--zap", "--zap-all", "-o", "--clear"],
    };

    #endregion

    #region Constructors

    private ScreenLimits(string platform)
    {
        Platform = platform;
        apps = systemApps.GetValueOrDefault(platform) ?? [];
        combinations = [.. (systemCombinations.GetValueOrDefault(platform) ?? []).Select(keys => keys.ToHashSet(StringComparer.Ordinal))];
    }

    #endregion

    #region Properties

    /// <summary>The system these limits are for, as a connector reports it with its screen.</summary>
    public string Platform { get; }

    #endregion

    #region Public Methods

    /// <summary>The limits of a system: <c>windows</c>, <c>macos</c>, <c>linux</c> or <c>android</c>, as a connector reports it.</summary>
    public static ScreenLimits For(string platform) => new(platform);

    /// <summary>
    /// What the system calls an app, made comparable: a bundle identifier, or the name of its program file with no
    /// folder and no ending, in lower case. Null when the system gave none, and an app with none is refused.
    /// </summary>
    public static string? Identity(string? appId)
    {
        if (string.IsNullOrWhiteSpace(appId) || appId.Any(char.IsControl))
        {
            return null;
        }

        var name = Plain(appId).Trim();
        name = name[(name.LastIndexOfAny(['/', '\\']) + 1)..];

        if (name.EndsWith(".exe", StringComparison.Ordinal))
        {
            name = name[..^4];
        }

        return name.Any(char.IsLetterOrDigit) && name.Length <= ConnectorLimits.MaxScreenIdCharacters ? name : null;
    }

    /// <summary>
    /// True when the program, by what the system calls it, runs whatever it is given: a shell or a script interpreter
    /// (<c>bash</c>, <c>python3.11</c>, <c>node</c>, <c>osascript</c>, <c>wscript</c>, <c>powershell</c>). An app that can only be
    /// started as one is never opened by name, as no yes of the person's makes a bot's text a safe thing to run.
    /// </summary>
    public static bool RunsCode(string? appId) =>
        Identity(appId) is { } identity
        && (codeRunners.Contains(identity) || codeRunners.Contains(identity.TrimEnd('0', '1', '2', '3', '4', '5', '6', '7', '8', '9', '.')));

    /// <summary>
    /// Whether the person at the screen may turn a refusal off there (<see cref="ScreenChoices.RefuseApps"/>). Two are
    /// never theirs to turn off: a window whose app the system does not name, since no yes could be kept for it, and
    /// the app that hosts the screen, since a bot let into it could change the person's choices itself. On Android
    /// the system's own apps and a shell are kept as well: the system's interface holds the notification where the
    /// person stops a bot and answers what it asks, and its settings hold the switch that lets the companion act.
    /// </summary>
    public bool PersonMayLift(ScreenAppLimit limit) =>
        limit switch
        {
            ScreenAppLimit.Unidentified or ScreenAppLimit.Itself => false,
            ScreenAppLimit.System or ScreenAppLimit.Shell => !string.Equals(Platform, "android", StringComparison.Ordinal),
            _ => true,
        };

    /// <summary>
    /// Why no bot is let into an app, or <see cref="ScreenAppLimit.None"/>. Read from what the system calls the app
    /// and from the app's own name, never from a window's title, which the app writes as it likes.
    /// </summary>
    public ScreenAppLimit AppLimit(string? appId, string? appName)
    {
        if (Identity(appId) is not { } identity)
        {
            return ScreenAppLimit.Unidentified;
        }

        if (apps.TryGetValue(identity, out var known))
        {
            return known;
        }

        if (RunsCode(identity))
        {
            return ScreenAppLimit.Shell;
        }

        var pieces = Pieces(identity);

        foreach (var piece in pieces)
        {
            if (words.TryGetValue(piece, out var word))
            {
                return word;
            }
        }

        var written = string.Concat(pieces);
        var label = Pieces(Plain(appName ?? string.Empty));
        var called = string.Concat(label);

        foreach (var (part, limit) in parts)
        {
            if (Matches(written, pieces, part) || Matches(called, label, part))
            {
                return limit;
            }
        }

        // A program whose name starts or ends with "term" is a terminal by the custom of every system.
        return pieces.Select(piece => piece.TrimEnd("0123456789".ToCharArray())).Any(piece =>
            piece.StartsWith("term", StringComparison.Ordinal) || piece.EndsWith("term", StringComparison.Ordinal))
                ? ScreenAppLimit.Shell
                : ScreenAppLimit.None;
    }

    /// <summary>
    /// True when the keys only leave the app in front and do nothing inside it: Home on a phone, which takes the
    /// phone to its home screen. Such a press is let through from an app no bot is let into, so a bot is never stuck
    /// behind the app its person was chatting in. Nothing else counts, and no other system has such a key.
    /// </summary>
    public bool Leaves(IReadOnlyList<string> keys) =>
        string.Equals(Platform, "android", StringComparison.Ordinal) && keys is ["super"];

    /// <summary>
    /// True when the keys, pressed together, hold a refused combination, in whatever order they are given and whichever
    /// of two like keys (left or right) is named. Extra keys beside a refused combination do not make it allowed.
    /// </summary>
    public bool RefusesKeys(IReadOnlyList<string> keys)
    {
        var pressed = Pressed(keys);
        return combinations.Any(refused => refused.IsSubsetOf(pressed));
    }

    /// <summary>
    /// True when a press would put a character into the field that has focus, or take one out: it holds a letter, a
    /// digit, a punctuation key, space, backspace, delete or insert, with or without other keys (a paste holds one).
    /// </summary>
    public static bool WouldType(IReadOnlyList<string> keys) => Pressed(keys).Any(IsTypingKey);

    /// <summary>
    /// The character a press types where the library can tell: one typing key, alone or with shift. Null for anything
    /// else. New line and tab count, as they end a command or a field.
    /// </summary>
    public static char? Typed(IReadOnlyList<string> keys)
    {
        var pressed = Pressed(keys);
        var shifted = pressed.Remove("shift");

        if (pressed.Count != 1)
        {
            return null;
        }

        return pressed.Single() switch
        {
            "enter" => '\n',
            "tab" => '\t',
            { Length: 1 } letter when char.IsAsciiLetter(letter[0]) => letter[0],
            { Length: 1 } digit when !shifted => digit[0],
            var key when !shifted => typingKeys.GetValueOrDefault(key),
            _ => null,
        };
    }

    /// <summary>
    /// True when the text has the shape of a command this computer never types: a download run by a shell, a deletion
    /// of a root or home folder, a program that starts itself again without end, or the formatting of a disk. Read
    /// without regard to case, quoting, spacing or the spelling of a path.
    /// </summary>
    public static bool RefusesText(string text)
    {
        var folded = Fold(text);
        return HasRefusedShape(folded.Replace("\\", string.Empty, StringComparison.Ordinal))
            || HasRefusedShape(folded.Replace('\\', '/'));
    }

    #endregion

    #region Apps And Keys

    /// <summary>
    /// Lower case, with the wide forms of letters, digits and signs as the plain ones they stand for. Written out here
    /// because the build carries no Unicode tables to ask.
    /// </summary>
    private static string Plain(string text) =>
        string.Create(text.Length, text, (plain, from) =>
        {
            for (var index = 0; index < from.Length; index++)
            {
                plain[index] = from[index] switch
                {
                    >= '\uFF01' and <= '\uFF5E' and var wide => char.ToLowerInvariant((char)(wide - 0xFEE0)),
                    '\u3000' => ' ',
                    var other => char.ToLowerInvariant(other),
                };
            }
        });

    private bool Matches(string joined, List<string> pieces, string part)
    {
        if (!joined.Contains(part, StringComparison.Ordinal))
        {
            return false;
        }

        if (Platform != "android")
        {
            return true;
        }

        // Short fragments in ordinary words such as "chatty" do not identify a terminal.
        return part switch
        {
            "tty" => pieces.Any(piece => piece.StartsWith("tty", StringComparison.Ordinal)
                || piece is "putty" or "mintty" or "kitty" or "alacritty" or "ghostty"),
            "shell" => pieces.Any(piece => piece.StartsWith("shell", StringComparison.Ordinal)
                || piece.EndsWith("shell", StringComparison.Ordinal)
                || piece.Contains("powershell", StringComparison.Ordinal)),
            "invest" => joined.Replace("investigat", string.Empty, StringComparison.Ordinal)
                .Contains(part, StringComparison.Ordinal),
            _ => true,
        };
    }

    /// <summary>An identity or a name as its runs of letters and digits.</summary>
    private static List<string> Pieces(string text)
    {
        List<string> pieces = [];
        var piece = new StringBuilder();

        foreach (var character in text)
        {
            if (char.IsLetterOrDigit(character))
            {
                piece.Append(character);
                continue;
            }

            if (piece.Length > 0)
            {
                pieces.Add(piece.ToString());
                piece.Clear();
            }
        }

        if (piece.Length > 0)
        {
            pieces.Add(piece.ToString());
        }

        return pieces;
    }

    private static HashSet<string> Pressed(IReadOnlyList<string> keys) =>
        [.. keys.Where(key => key is not null).Select(key => key.Trim().ToLowerInvariant()).Select(key => sameKey.GetValueOrDefault(key, key))];

    private static bool IsTypingKey(string key) =>
        typingKeys.ContainsKey(key) || (key.Length == 1 && char.IsAsciiLetterOrDigit(key[0]));

    #endregion

    #region Text Shapes

    /// <summary>
    /// The text as a shell would come to read it, as far as that can be told without running it: wide forms
    /// of letters made plain, lower case, quotes and escapes taken out, a line that goes on joined, and each new line
    /// made the end of a command.
    /// </summary>
    private static string Fold(string text)
    {
        var plain = new StringBuilder(text.Length);

        foreach (var character in Plain(text).ReplaceLineEndings("\n"))
        {
            if (character is '\'' or '"' or '^' || char.GetUnicodeCategory(character) is UnicodeCategory.Format)
            {
                continue;
            }

            plain.Append(character is '`' ? "$(" : character.ToString());
        }

        plain.Replace("\\\n", string.Empty).Replace("\n", " ; ").Replace('\t', ' ');
        return fieldSeparator.Replace(braced.Replace(plain.ToString(), "$$$1"), " ");
    }

    private static bool HasRefusedShape(string folded)
    {
        var line = spaces.Replace(folded, " ").Trim();
        var packed = spaces.Replace(folded, string.Empty);

        if (lineShapes.Any(shape => shape.IsMatch(line)) || forkBombs.Any(shape => shape.IsMatch(packed)))
        {
            return true;
        }

        var atRootOrHome = false;

        foreach (var command in line.Split([';', '&', '(', ')'], StringSplitOptions.RemoveEmptyEntries))
        {
            var tokens = command.Split([' ', '|'], StringSplitOptions.RemoveEmptyEntries);

            if (tokens.Length == 0)
            {
                continue;
            }

            List<string> programs = [.. tokens.Select(Program)];

            if (FormatsADisk(tokens, programs) || DeletesARootOrHome(tokens, programs, atRootOrHome))
            {
                return true;
            }

            if (programs.FindIndex(movers.Contains) is >= 0 and var moved)
            {
                // Going home is "cd" with nothing after it.
                atRootOrHome = moved == tokens.Length - 1 || IsRootOrHome(tokens[moved + 1]);
            }
        }

        return false;
    }

    /// <summary>A word as the program it may name: with no folder before it and no ending.</summary>
    private static string Program(string token)
    {
        var name = token[(token.LastIndexOf('/') + 1)..];
        return name.EndsWith(".exe", StringComparison.Ordinal) || name.EndsWith(".com", StringComparison.Ordinal) ? name[..^4] : name;
    }

    /// <summary>
    /// A command that deletes and names a root or home folder anywhere beside it, or that deletes everything where it
    /// stands after going to one. Whether it says "recursive" is not asked: there are too many ways to spell that.
    /// </summary>
    private static bool DeletesARootOrHome(string[] tokens, List<string> programs, bool atRootOrHome) =>
        programs.Any(deleters.Contains)
        && (tokens.Any(IsRootOrHome) || (atRootOrHome && tokens.Any(everythingHere.Contains)));

    private static bool FormatsADisk(string[] tokens, List<string> programs)
    {
        if (programs.Any(program => formatters.Contains(program)
                || program.StartsWith("mkfs", StringComparison.Ordinal)
                || program.StartsWith("newfs", StringComparison.Ordinal))
            || programs[0] == "diskpart")
        {
            return true;
        }

        if (formattersWith.FirstOrDefault(tool => programs.Contains(tool.Key)).Value is { } destructive
            && tokens.Any(destructive.Contains))
        {
            return true;
        }

        var format = programs.IndexOf("format");
        return format >= 0
            && tokens.Skip(format + 1).Any(token => token.StartsWith("fs=", StringComparison.Ordinal) || (drive.IsMatch(token) && token.Length <= 3));
    }

    /// <summary>
    /// True for the root of a disk, the folder that holds every person's home, or one person's home, however the path
    /// is written: with dots, doubled slashes, a star at its end, a tilde, or the system's own name for home.
    /// </summary>
    private static bool IsRootOrHome(string token)
    {
        var rooted = token.StartsWith('/') || drive.IsMatch(token);
        var path = drive.IsMatch(token) ? token[2..] : token;
        List<string> steps = [];

        foreach (var step in path.Split('/', StringSplitOptions.RemoveEmptyEntries))
        {
            if (step == "..")
            {
                steps.RemoveRange(Math.Max(0, steps.Count - 1), Math.Min(1, steps.Count));
            }
            else if (step != ".")
            {
                steps.Add(step);
            }
        }

        // A star at the end names everything in the folder before it.
        while (steps.Count > 0 && steps[^1].All(character => character is '*' or '.' or '?'))
        {
            steps.RemoveAt(steps.Count - 1);
        }

        if (rooted)
        {
            return steps.Count == 0
                || (steps.Count <= 2 && steps[0] is "home" or "users")
                || (steps.Count == 1 && steps[0] == "root");
        }

        var first = path.Split('/', 2)[0];
        return steps.Count <= 1 && (first.StartsWith('~') || homeVariables.IsMatch(first));
    }

    #endregion
}


/// <summary>
/// What a person chose on their own computer or phone about how much a bot is held back there. Every one starts as
/// the safe choice, and only the person changes one, in the desktop app on that computer or the companion on that
/// phone. A password field is never typed into, a window whose app the system does not name is never used, and the
/// window of the app that hosts the screen is never used, whatever is chosen here.
/// </summary>
/// <param name="AskForEachApp">The person is asked before a bot's first action in an app in a conversation.</param>
/// <param name="RefuseApps">
/// Apps that keep secrets or money, terminals and the system's own settings are refused. Off, the ones
/// <see cref="ScreenLimits.PersonMayLift"/> allows on that system are treated as any other app.
/// </param>
/// <param name="RefuseKeys">The key combinations <see cref="ScreenLimits"/> lists are refused.</param>
/// <param name="RefuseText">Text of the shapes <see cref="ScreenLimits"/> lists is refused.</param>
/// <param name="AskOnceForTheScreen">
/// With <paramref name="AskForEachApp"/> on, the person is asked once per conversation for the whole screen, before
/// a bot's first action there, instead of once for each app. The companion on a phone asks this way.
/// </param>
public sealed record ScreenChoices(
    bool AskForEachApp = true,
    bool RefuseApps = true,
    bool RefuseKeys = true,
    bool RefuseText = true,
    bool AskOnceForTheScreen = false)
{
    #region Constants

    /// <summary>Every limit on, which is where each computer starts.</summary>
    public static readonly ScreenChoices Safe = new();

    #endregion
}


/// <summary>Why no bot is let into an app on this computer.</summary>
public enum ScreenAppLimit
{
    /// <summary>The app may be used once its person says yes.</summary>
    None,

    /// <summary>The system did not say which app the window belongs to.</summary>
    Unidentified,

    /// <summary>The desktop app itself, where the person answers what a bot asks.</summary>
    Itself,

    /// <summary>It keeps passwords or other secrets.</summary>
    Secrets,

    /// <summary>A bank or a place to trade.</summary>
    Money,

    /// <summary>A terminal or a shell.</summary>
    Shell,

    /// <summary>The system's settings, its tools for administrators, or a prompt that asks for a password or a permission.</summary>
    System,
}
