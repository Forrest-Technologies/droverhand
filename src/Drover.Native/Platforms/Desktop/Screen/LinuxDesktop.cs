namespace Drover.Native.Platform;

/// <summary>What a Linux session says of its accessibility service, which is how a window's contents are read.</summary>
internal enum LinuxAccessibility
{
    /// <summary>The service runs and apps are told to answer it.</summary>
    Running,

    /// <summary>The service is installed and is not running, or apps are not told to answer it. The app can turn it on.</summary>
    NotRunning,

    /// <summary>The session has no such service to start.</summary>
    NotInstalled,
}


/// <summary>
/// The kind of a Linux desktop session and the desktop that runs it, read from the session's own environment: the
/// variables a login manager sets, and the socket a compositor names for itself. Nothing is started to find out.
/// </summary>
/// <param name="Session"><c>x11</c>, <c>wayland</c>, or empty where the environment names no display.</param>
/// <param name="Desktop">The desktop's own short name in lower case, such as <c>gnome</c>, or empty when none is named.</param>
internal sealed record LinuxDesktop(string Session, string Desktop)
{
    #region Constants

    public const string X11 = "x11";

    public const string Wayland = "wayland";

    /// <summary>A session with no display at all, as a service or a remote shell has.</summary>
    public static readonly LinuxDesktop None = new(string.Empty, string.Empty);

    // The longest desktop name repeated to the person. A name comes from the environment, so it is kept short.
    private const int LongestName = 24;

    // How the desktops spell their own names, for the sentence a person reads.
    private static readonly Dictionary<string, string> names = new(StringComparer.Ordinal)
    {
        ["gnome"] = "GNOME",
        ["kde"] = "KDE Plasma",
        ["sway"] = "Sway",
        ["hyprland"] = "Hyprland",
        ["niri"] = "niri",
        ["labwc"] = "labwc",
        ["xfce"] = "Xfce",
        ["cinnamon"] = "Cinnamon",
        ["mate"] = "MATE",
        ["lxqt"] = "LXQt",
        ["lxde"] = "LXDE",
        ["budgie"] = "Budgie",
        ["pantheon"] = "Pantheon",
        ["cosmic"] = "COSMIC",
        ["unity"] = "Unity",
        ["i3"] = "i3",
    };

    // A compositor that names a socket of its own says which desktop this is, whatever the login manager wrote.
    private static readonly (string Variable, string Desktop)[] sockets =
    [
        ("SWAYSOCK", "sway"),
        ("HYPRLAND_INSTANCE_SIGNATURE", "hyprland"),
        ("NIRI_SOCKET", "niri"),
    ];

    private static readonly string[] desktopVariables = ["XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"];

    #endregion

    #region Properties

    /// <summary>The session as a person would say it: "X11 on GNOME", "Wayland", or empty for no session.</summary>
    public string Named
    {
        get
        {
            var kind = Session switch
            {
                X11 => "X11",
                Wayland => "Wayland",
                _ => string.Empty,
            };

            if (kind.Length == 0 || Desktop.Length == 0)
            {
                return kind;
            }

            return $"{kind} on {names.GetValueOrDefault(Desktop, Desktop)}";
        }
    }

    #endregion

    #region Public Methods

    /// <summary>Reads the session from the environment, through a function that answers one variable.</summary>
    public static LinuxDesktop Detect(Func<string, string?> variable)
    {
        var said = variable("XDG_SESSION_TYPE")?.Trim().ToLowerInvariant();
        var session = said switch
        {
            X11 or Wayland => said,

            // A session started by hand names no type: the display it was given says which it is.
            _ when !string.IsNullOrEmpty(variable("WAYLAND_DISPLAY")) => Wayland,
            _ when !string.IsNullOrEmpty(variable("DISPLAY")) => X11,
            _ => string.Empty,
        };

        return session.Length == 0 ? None : new(session, DesktopOf(variable));
    }

    #endregion

    #region Private Methods

    private static string DesktopOf(Func<string, string?> variable)
    {
        foreach (var (socket, desktop) in sockets)
        {
            if (!string.IsNullOrEmpty(variable(socket)))
            {
                return desktop;
            }
        }

        // "ubuntu:GNOME" names the distribution's flavour first and the desktop after it.
        var parts = desktopVariables
            .SelectMany(name => (variable(name) ?? string.Empty).Split(':', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
            .Select(Short)
            .Where(part => part.Length > 0)
            .ToList();

        return parts.FirstOrDefault(names.ContainsKey) ?? parts.FirstOrDefault() ?? string.Empty;
    }

    // "plasma", "plasmawayland" and "KDE" are one desktop, and so are "gnome-xorg" and "GNOME". Anything else is kept
    // as letters, digits and hyphens only, since it is repeated to the person.
    private static string Short(string name)
    {
        var lower = name.ToLowerInvariant();

        if (lower.Contains("plasma", StringComparison.Ordinal) || lower == "kde")
        {
            return "kde";
        }

        if (lower.StartsWith("gnome", StringComparison.Ordinal))
        {
            return "gnome";
        }

        if (lower.Contains("cinnamon", StringComparison.Ordinal))
        {
            return "cinnamon";
        }

        if (lower.StartsWith("sway", StringComparison.Ordinal))
        {
            return "sway";
        }

        var kept = new string([.. lower.Where(letter => char.IsAsciiLetterOrDigit(letter) || letter == '-')]);
        return kept.Length > LongestName ? kept[..LongestName] : kept;
    }

    #endregion
}


/// <summary>
/// What the checks ask of the session that only the session can answer, each through the session's message bus.
/// They are functions so that the checks are told apart from the bus, which a test has none of.
/// </summary>
/// <param name="Accessibility">Whether the accessibility service runs.</param>
/// <param name="TurnOnAccessibility">Starts the accessibility service and tells apps to answer it.</param>
internal sealed record ScreenProbes(
    Func<CancellationToken, Task<LinuxAccessibility>> Accessibility,
    Func<CancellationToken, Task> TurnOnAccessibility);
