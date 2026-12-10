namespace Drover.Native.Platform;

/// <summary>
/// What the system says about offering this computer's screen, beside the driver. The checks are Windows's
/// (docs/architecture/22-your-own-computer.md, "Asked when needed"): the app runs in a session that has a desktop, the
/// driver is kept where Windows lets a program be started from, and a window of a program that runs as administrator
/// is never used. macOS and Linux have their own checks, which are not built, so their screens are not offered yet.
/// </summary>
internal static class ScreenPlatform
{
    #region Constants

    public const string ElevatedSentence = "That window runs as administrator, so a bot cannot use it.";

    private const uint ProcessQueryLimitedInformation = 0x1000;

    private const uint TokenQuery = 0x0008;

    private const int TokenElevation = 20;

    private const uint DesktopReadObjects = 0x0001;

    #endregion

    #region Public Methods

    /// <summary>
    /// What stands between this computer's screen and bots, one line for each condition, from what was read of the
    /// system. Only Windows is offered for now. Session 0 is where services run and has no desktop a person sees. A
    /// program under <c>WindowsApps</c> is started by Windows for its own package only, so a driver kept there could
    /// not be started by this app.
    /// </summary>
    public static ScreenReport Report(ScreenFacts facts) => facts switch
    {
        { HasDriver: false } => ScreenReport.NotInThisBuild,
        { System: "windows" } => new(
        [
            new(ScreenCheckKind.WindowsSession, facts.Session == 0 ? ScreenFinding.NoDesktopSession : ScreenFinding.Passed),
            new(ScreenCheckKind.DriverFolder, IsUnderWindowsApps(facts.DriverFolder) ? ScreenFinding.ProtectedFolder : ScreenFinding.Passed),
        ]),
        { System: "linux" } => Linux(facts),
        _ => ScreenReport.NotInThisBuild,
    };

    /// <summary>The facts of this computer now.</summary>
    public static ScreenFacts Read(DriverStore store) =>
        new(LocalProcess.Platform, LocalProcess.Session, System.IO.Path.GetFullPath(store.VersionFolder), store.Artifact is not null)
        {
            Version = Environment.OSVersion.Version,
            Linux = OperatingSystem.IsLinux() ? LinuxDesktop.Detect(Environment.GetEnvironmentVariable) : LinuxDesktop.None,
        };

    public static bool IsUnderWindowsApps(string folder) =>
        folder.Split('\\', '/').Any(part => string.Equals(part, "WindowsApps", StringComparison.OrdinalIgnoreCase));

    /// <summary>
    /// True when the program runs as administrator while this app does not, or when Windows will not say. Its
    /// windows take no input from a program that is not elevated, so a bot is told in words instead.
    /// </summary>
    public static bool IsElevated(int pid)
    {
        if (!OperatingSystem.IsWindows() || Environment.IsPrivilegedProcess)
        {
            return false;
        }

        var program = OpenProcess(ProcessQueryLimitedInformation, false, (uint)pid);

        if (program == IntPtr.Zero)
        {
            return true;
        }

        try
        {
            if (!OpenProcessToken(program, TokenQuery, out var token))
            {
                return true;
            }

            try
            {
                return !GetTokenInformation(token, TokenElevation, out var elevated, sizeof(int), out _) || elevated != 0;
            }
            finally
            {
                CloseHandle(token);
            }
        }
        finally
        {
            CloseHandle(program);
        }
    }

    /// <summary>
    /// True while the desktop that takes input is not this session's own: the computer is locked, or Windows is
    /// showing a prompt on its secure desktop. Nothing runs then.
    /// </summary>
    public static bool IsLocked()
    {
        if (!OperatingSystem.IsWindows())
        {
            return false;
        }

        var desktop = OpenInputDesktop(0, false, DesktopReadObjects);

        if (desktop == IntPtr.Zero)
        {
            return true;
        }

        CloseDesktop(desktop);
        return false;
    }

    #endregion

    #region Private Methods

    // A Linux session: which kind it is and whose, and, where the driver can use it, the service windows are read
    // through. X11 is the session the driver uses; a session it cannot use says so and asks nothing more.
    private static ScreenReport Linux(ScreenFacts facts)
    {
        var session = facts.Linux.Session switch
        {
            LinuxDesktop.X11 => ScreenFinding.Passed,
            LinuxDesktop.Wayland => ScreenFinding.DesktopNotSupported,
            _ => ScreenFinding.NoSession,
        };
        List<ScreenCheck> checks = [new(ScreenCheckKind.LinuxSession, session, facts.Linux.Named is { Length: > 0 } named ? named : null)];

        if (session is ScreenFinding.Passed)
        {
            checks.Add(new(ScreenCheckKind.LinuxAccessibility, facts.Accessibility switch
            {
                LinuxAccessibility.Running => ScreenFinding.Passed,
                LinuxAccessibility.NotRunning => ScreenFinding.AccessibilityNotRunning,
                _ => ScreenFinding.AccessibilityNotInstalled,
            }));
        }

        return new(checks);
    }

    #endregion

    #region Windows

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr OpenProcess(uint access, [MarshalAs(UnmanagedType.Bool)] bool inherit, uint pid);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CloseHandle(IntPtr handle);

    [DllImport("advapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);

    [DllImport("advapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetTokenInformation(IntPtr token, int kind, out int value, int length, out int needed);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr OpenInputDesktop(uint flags, [MarshalAs(UnmanagedType.Bool)] bool inherit, uint access);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CloseDesktop(IntPtr desktop);

    #endregion
}


/// <summary>
/// What the checks of the screen are read from: the system and its version, the session this app runs in, the folder
/// the driver is kept in, and whether the pin has a package for this computer.
/// </summary>
internal sealed record ScreenFacts(string System, int Session, string DriverFolder, bool HasDriver)
{
    /// <summary>The version of the system, which decides the settings page a fix opens.</summary>
    public Version Version { get; init; } = new(0, 0);

    /// <summary>On Linux, the kind of the session and its desktop.</summary>
    public LinuxDesktop Linux { get; init; } = LinuxDesktop.None;

    /// <summary>On Linux, what the session says of its accessibility service.</summary>
    public LinuxAccessibility Accessibility { get; init; }
}
