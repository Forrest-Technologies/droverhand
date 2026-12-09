namespace Drover.Adapters.Docker;

/// <summary>
/// The fixed programs the adapter runs inside a sandbox. Each takes what varies (a path, a command's token) as an
/// argument, never as part of the script text, so nothing a bot or a model wrote is ever parsed as shell.
/// </summary>
internal static class Scripts
{
    #region Constants

    /// <summary>Exit code of the read and list scripts for a path that is not there.</summary>
    public const int MissingExit = 44;

    /// <summary>Exit code of the read script for a folder, and of the list script for a file.</summary>
    public const int WrongKindExit = 45;

    private const string PidFolder = "/run/drover";

    /// <summary>
    /// Records the pid of the shell, which leads its own session and process group, then runs the program as its child
    /// and leaves with the program's code. Killing the group ends the shell, the program and all they started.
    /// </summary>
    private static readonly string wrapScript =
        $"mkdir -p {PidFolder} && echo $$ > \"{PidFolder}/$0.pid\" && {{ \"$@\"; code=$?; rm -f \"{PidFolder}/$0.pid\"; exit $code; }}";

    /// <summary>
    /// Waits briefly for the pid file, because a cancel can arrive before the wrapper has written it, then kills the
    /// group. No file after the wait means the command already ended.
    /// </summary>
    private static readonly string killScript = string.Join(
        ' ',
        $"for _ in $(seq 20); do [ -s \"{PidFolder}/$0.pid\" ] && break; sleep 0.1; done;",
        $"p=$(cat \"{PidFolder}/$0.pid\" 2>/dev/null) && [ -n \"$p\" ] || exit 0;",
        $"kill -s KILL -- \"-$p\" 2>/dev/null; rm -f \"{PidFolder}/$0.pid\"; exit 0");

    private static readonly string writeScript = "mkdir -p -- \"$(dirname -- \"$1\")\" && cat > \"$1\"";

    private static readonly string readScript = $"[ -e \"$1\" ] || exit {MissingExit}; [ -d \"$1\" ] && exit {WrongKindExit}; exec cat -- \"$1\"";

    private static readonly string findEntries = "exec find \"$1\" -mindepth 1 -maxdepth 1 -printf '%f\\0%y\\0%s\\0%T@\\0'";

    private static readonly string listScript =
        $"[ -d \"$1\" ] || {{ [ -e \"$1\" ] && exit {WrongKindExit}; exit {MissingExit}; }}; {findEntries}";

    #endregion

    #region Public Methods

    /// <summary>The program and its arguments, run as the leader of a new session, tagged with <paramref name="token"/> for the kill.</summary>
    public static string[] Command(string token, CommandRequest command) =>
        ["setsid", "-w", "bash", "-c", wrapScript, token, command.Program, .. command.Arguments];

    public static string[] KillGroup(string token) => ["bash", "-c", killScript, token];

    public static string[] WriteFile(string path) => ["bash", "-c", writeScript, "bash", path];

    public static string[] ReadFile(string path) => ["bash", "-c", readScript, "bash", path];

    public static string[] ListFiles(string path) => ["bash", "-c", listScript, "bash", path];

    #endregion
}
