namespace Drover.Engine.Sandboxes;

/// <summary>
/// Fixed commands Drover runs in a sandbox for a person's power controls, as a program and its arguments. None holds
/// text from a person, a bot, or the sandbox.
/// </summary>
public static class SandboxCommands
{
    #region Properties

    /// <summary>How long stopping everything may take before the provider stops the command itself.</summary>
    public static TimeSpan StopLimit { get; } = TimeSpan.FromSeconds(15);

    #endregion

    #region Public Methods

    /// <summary>
    /// Ends every process of the sandbox's user, this command's own shell included, so what a bot or a person left
    /// running stops and the files stay. The provider's own service in the sandbox is not that user's process, so it
    /// keeps answering. Its output is not read and its exit code means nothing: the shell ends itself.
    /// </summary>
    public static CommandRequest StopEverything() => new()
    {
        Program = "/bin/bash",
        Arguments = ["-c", "kill -KILL -1"],
        Timeout = StopLimit,
    };

    #endregion
}
