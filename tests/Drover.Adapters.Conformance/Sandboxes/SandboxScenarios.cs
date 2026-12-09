namespace Drover.Adapters.Conformance.Sandboxes;

/// <summary>The situations every sandbox adapter must handle. Offline, each has a fixture of the same name.</summary>
public static class SandboxScenarios
{
    #region Properties

    public const string CreatesWithMetadata = "creates_with_metadata";

    public const string KeepsAlive = "keeps_alive";

    public const string RunsACommand = "runs_a_command";

    public const string ExitsZero = "exits_zero";

    public const string RoundTripsBinary = "round_trips_binary";

    public const string ListsFiles = "lists_files";

    public const string DeniesNetwork = "denies_network";

    public const string PausesAndResumes = "pauses_and_resumes";

    public const string RefusesAPausedSandbox = "refuses_a_paused_sandbox";

    public const string PausesAPausedSandbox = "pauses_a_paused_sandbox";

    public const string Destroys = "destroys";

    public const string RefusesAnotherGroupsHandle = "refuses_another_groups_handle";

    public const string RefusesAWrongToken = "refuses_a_wrong_token";

    public const string KillsOnCancel = "kills_on_cancel";

    public const string StopsAtTheTimeLimit = "stops_at_the_time_limit";

    public const string ReportsWhatItCanDo = "reports_what_it_can_do";

    public const string RefusesWhatItDoesNotClaim = "refuses_what_it_does_not_claim";

    public const string CreatesOncePerKey = "creates_once_per_key";

    public const string ResumeKeepsARunningSandbox = "resume_keeps_a_running_sandbox";

    public const string ReportsAGoneSandbox = "reports_a_gone_sandbox";

    public const string PausesAtTheIdleTime = "pauses_at_the_idle_time";

    public const string PassesStdinEnvironmentAndFolder = "passes_stdin_environment_and_folder";

    public const string ReportsAMissingPath = "reports_a_missing_path";

    public const string ResolvesRelativePathsUnderHome = "resolves_relative_paths_under_home";

    /// <summary>Listed only for an adapter that claims <see cref="SandboxCapabilities.CpuAtCreate"/>.</summary>
    public const string CreatesWithTheAskedCpu = "creates_with_the_asked_cpu";

    /// <summary>Listed only for an adapter that claims <see cref="SandboxCapabilities.MemoryAtCreate"/>.</summary>
    public const string CreatesWithTheAskedMemory = "creates_with_the_asked_memory";

    /// <summary>Listed only for an adapter that claims <see cref="NetworkAccess.Allowlist"/>.</summary>
    public const string AllowsOnlyListedHosts = "allows_only_listed_hosts";

    /// <summary>Listed only for an adapter that claims <see cref="NetworkAccess.Open"/>.</summary>
    public const string OpenDeniesPrivateRanges = "open_denies_private_ranges";

    /// <summary>Listed only for an adapter that claims <see cref="SandboxCapabilities.Desktop"/>.</summary>
    public const string HasTheDesktopTools = "has_the_desktop_tools";

    #endregion
}
