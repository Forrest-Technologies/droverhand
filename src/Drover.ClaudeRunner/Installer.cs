namespace Drover.ClaudeRunner;

/// <summary>
/// Installs the provider's command line tool the first time a sign-in needs it, with the provider's own installer,
/// into the tool's volume. Nothing is installed when the runner starts, so a server where nobody signs in with a Claude
/// plan never fetches the tool. The tool counts as installed only once it answers with its version. One install runs
/// at a time, and no sign-in starts while it runs. A failed install is reported for a short while, with the
/// installer's last output in the log, and the next sign-in after that tries again.
/// </summary>
public sealed class Installer(IOptions<RunnerOptions> options, ClaudeCli cli, TimeProvider time, ILogger<Installer> logger)
{
    #region Private Fields

    /// <summary>How long a sign-in waits for a check or install before it is told to try again.</summary>
    private static readonly TimeSpan briefWait = TimeSpan.FromSeconds(5);

    private readonly Lock sync = new();

    private Task? running;

    private DateTimeOffset? failedAt;

    private bool installed;

    #endregion

    #region Properties

    /// <summary>True once the tool has answered with its version.</summary>
    public bool IsInstalled
    {
        get
        {
            lock (sync)
            {
                return installed;
            }
        }
    }

    /// <summary>True while a check or an install runs.</summary>
    public bool IsInstalling
    {
        get
        {
            lock (sync)
            {
                return running is { IsCompleted: false };
            }
        }
    }

    #endregion

    #region Public Methods

    /// <summary>
    /// Whether the tool is ready. When it is not known to be, this checks it and installs it if needed, unless that
    /// already runs or failed lately, and waits a few seconds for the answer, so a tool that is already in place is
    /// found at the first sign-in after a restart.
    /// </summary>
    public async Task<InstallState> Ensure()
    {
        Task preparing;

        lock (sync)
        {
            if (installed)
            {
                return InstallState.Installed;
            }

            if (running is not { IsCompleted: false })
            {
                if (failedAt is { } failed && time.GetUtcNow() - failed < options.Value.InstallRetryAfter)
                {
                    return InstallState.Failed;
                }

                failedAt = null;
                running = Task.Run(Prepare);
            }

            preparing = running;
        }

        await preparing.WaitAsync(briefWait, time).ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);

        lock (sync)
        {
            return installed ? InstallState.Installed
                : running is { IsCompleted: false } ? InstallState.Installing
                : InstallState.Failed;
        }
    }

    #endregion

    #region Private Methods

    /// <summary>Checks for the tool, installs it when it does not answer, and records how that went. Never throws.</summary>
    private async Task Prepare()
    {
        var ready = false;

        try
        {
            if (await cli.Version(CancellationToken.None) is { } found)
            {
                logger.LogInformation("Claude Code {Version} is installed", found);
                ready = true;
            }
            else
            {
                logger.LogInformation("Installing the Claude Code command line tool with the provider's installer");
                var (exit, tail) = await cli.Install(CancellationToken.None);
                var version = exit == 0 ? await cli.Version(CancellationToken.None) : null;

                if (version is not null)
                {
                    logger.LogInformation("Claude Code {Version} is installed", version);
                    ready = true;
                }
                else
                {
                    logger.LogWarning("The Claude Code command line tool could not be installed. The installer ended with exit code {ExitCode}; its last output was: {Output}", exit, tail);
                }
            }
        }
        catch (Exception failure)
        {
            // Any failure is a failed install, never a stuck one; it is tried again after a short while.
            logger.LogWarning("The installer did not finish: {Failure}", failure.GetType().Name);
        }

        lock (sync)
        {
            installed = ready;
            failedAt = ready ? null : time.GetUtcNow();
        }
    }

    #endregion
}


public enum InstallState
{
    Installed,
    Installing,
    Failed,
}
