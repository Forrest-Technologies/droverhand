namespace Drover.ClaudeRunner;

/// <summary>
/// What the runner reads under <c>ClaudeRunner</c>. The defaults match the runner's image: the command line tool the
/// official installer put in its volume, one folder per profile in the profiles volume, and scratch space in
/// <c>/tmp</c>, which is the only other place the container may write.
/// </summary>
public sealed class RunnerOptions
{
    #region Private Fields

    public const string Section = "ClaudeRunner";

    /// <summary>The shortest shared secret the runner starts with.</summary>
    public const int ShortestSecret = 32;

    /// <summary>The runner's own variable that names the version the installer installs, given to the installer only.</summary>
    public const string VersionVariable = "CLAUDE_CODE_VERSION";

    #endregion

    #region Properties

    /// <summary>The command line tool, as the official installer leaves it in the tool's volume.</summary>
    public string CliPath { get; set; } = "/opt/claude/.local/bin/claude";

    /// <summary>
    /// The script that runs the provider's official installer, which puts the tool at <see cref="CliPath"/>. It runs
    /// at the first sign-in that finds no tool, not when the runner starts.
    /// </summary>
    public string InstallerPath { get; set; } = "/usr/local/bin/install-claude";

    /// <summary>The home the installer runs in: the tool's volume.</summary>
    public string InstallHome { get; set; } = "/opt/claude";

    /// <summary>How long one install may take.</summary>
    public TimeSpan InstallTimeout { get; set; } = TimeSpan.FromMinutes(10);

    /// <summary>How long a failed install is reported before the next sign-in tries again.</summary>
    public TimeSpan InstallRetryAfter { get; set; } = TimeSpan.FromMinutes(1);

    /// <summary>One folder per profile, each the tool's private configuration folder, mode 0700.</summary>
    public string ProfilesPath { get; set; } = "/var/lib/claude-runner/profiles";

    /// <summary>One empty folder per turn, removed when the turn ends.</summary>
    public string WorkPath { get; set; } = "/tmp/claude-runner";

    /// <summary>The secret the server sends as a bearer credential. <see cref="SecretFile"/> is read when this is empty.</summary>
    public string? Secret { get; set; }

    public string? SecretFile { get; set; }

    /// <summary>
    /// Turns that may run at once in all. Another is answered 503 at once. With <see cref="MostSignIns"/> it is sized to
    /// the default memory limit of the compose service: about 100 MB for the runner, 150 MB for each waiting sign-in
    /// and 250 MB for each turn (docs/self-hosting.md#claude-plan).
    /// </summary>
    public int MostTurns { get; set; } = 8;

    /// <summary>Turns of one profile that may run at once. Another waits its turn in the profile's short queue.</summary>
    public int MostTurnsPerProfile { get; set; } = 2;

    /// <summary>Turns of one profile that may wait for a place. Another is answered 503 at once.</summary>
    public int MostQueuedPerProfile { get; set; } = 4;

    /// <summary>How long a queued turn waits for its place before it is answered 503.</summary>
    public TimeSpan QueueWait { get; set; } = TimeSpan.FromSeconds(30);

    /// <summary>Sign-ins that may wait for a pasted code at once.</summary>
    public int MostSignIns { get; set; } = 4;

    public TimeSpan TurnTimeout { get; set; } = TimeSpan.FromMinutes(10);

    /// <summary>How long a sign-in waits for its pasted code before its process and profile are removed.</summary>
    public TimeSpan SignInTimeout { get; set; } = TimeSpan.FromMinutes(10);

    /// <summary>How long a short command (status, sign-out, the sign-in's first lines, a pasted code) may take.</summary>
    public TimeSpan CommandTimeout { get; set; } = TimeSpan.FromSeconds(60);

    /// <summary>The most a turn may write to standard output in all.</summary>
    public long MostOutputBytes { get; set; } = 32L * 1024 * 1024;

    /// <summary>The longest single line of standard output.</summary>
    public int MostLineBytes { get; set; } = 8 * 1024 * 1024;

    /// <summary>
    /// The runner's own variables a child process is also given, when set: the way out to the provider through a proxy
    /// and the certificates to trust. Nothing else of the runner's environment reaches a child.
    /// </summary>
    public static IReadOnlyList<string> ForwardedVariables { get; } =
        ["HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS"];

    #endregion

    #region Public Methods

    /// <summary>The shared secret, from <see cref="Secret"/> or else <see cref="SecretFile"/>, or null when neither holds one.</summary>
    public string? ReadSecret()
    {
        if (!string.IsNullOrWhiteSpace(Secret))
        {
            return Secret.Trim();
        }

        return !string.IsNullOrWhiteSpace(SecretFile) && File.Exists(SecretFile) ? File.ReadAllText(SecretFile).Trim() : null;
    }

    #endregion
}
