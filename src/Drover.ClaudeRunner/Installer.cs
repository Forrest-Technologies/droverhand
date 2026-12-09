namespace Drover.ClaudeRunner;

/// <summary>
/// Installs the provider's command line tool the first time a sign-in needs it, with the provider's own installer,
/// into the tool's volume. Nothing is installed when the runner starts, so a server where nobody signs in with a Claude
/// plan never fetches the tool. One install runs at a time; a sign-in that comes while it runs is told so. A failed
/// install is reported for a short while, and the next sign-in after that tries again.
/// </summary>
public sealed class Installer(IOptions<RunnerOptions> options, ClaudeCli cli, TimeProvider time, ILogger<Installer> logger)
{
    #region Private Fields

    private readonly Lock sync = new();

    private Task? running;

    private DateTimeOffset? failedAt;

    #endregion

    #region Properties

    /// <summary>True while an install runs.</summary>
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

    /// <summary>Whether the tool is ready, and when it is not, starts an install unless one runs or one failed lately.</summary>
    public InstallState Ensure()
    {
        if (cli.IsInstalled())
        {
            return InstallState.Installed;
        }

        lock (sync)
        {
            if (running is { IsCompleted: false })
            {
                return InstallState.Installing;
            }

            if (failedAt is { } failed && time.GetUtcNow() - failed < options.Value.InstallRetryAfter)
            {
                return InstallState.Failed;
            }

            failedAt = null;
            running = Task.Run(Install);
            return InstallState.Installing;
        }
    }

    #endregion

    #region Private Methods

    private async Task Install()
    {
        logger.LogInformation("Installing the Claude Code command line tool with the provider's installer");
        var installed = false;

        try
        {
            installed = await cli.Install(CancellationToken.None);
        }
        catch (Exception failure) when (failure is ToolNotStartedException or OperationCanceledException or OutputTooLargeException or IOException)
        {
            logger.LogWarning(failure, "The installer did not finish");
        }

        if (installed)
        {
            logger.LogInformation("The Claude Code command line tool is installed");
            return;
        }

        logger.LogWarning("The Claude Code command line tool could not be installed");

        lock (sync)
        {
            failedAt = time.GetUtcNow();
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
