namespace Drover.Native.Platform;

/// <summary>
/// Starting the app again from a check that needs it, such as a permission the system applies only to a program
/// started after it was given. A marker file says the person was on the computers screen, so the app opens there
/// again and they do not have to find their way back (docs/architecture/22-your-own-computer.md, "Asked when needed").
/// </summary>
internal static class AppRestart
{
    #region Properties

    /// <summary>The file whose presence says the app was started again from the check panel.</summary>
    public static string MarkerFile => System.IO.Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Drover", "Screen", "return-to-checks");

    #endregion

    #region Public Methods

    /// <summary>
    /// What starts this app again: on macOS a new instance of the bundle the program is inside, elsewhere the program
    /// itself with the arguments it was started with. Null when the program's own path is not known.
    /// </summary>
    public static (string Program, IReadOnlyList<string> Arguments)? Command(string system, string? program, IReadOnlyList<string> arguments)
    {
        if (string.IsNullOrEmpty(program))
        {
            return null;
        }

        if (system == "macos" && Bundle(program) is { } bundle)
        {
            return ("/usr/bin/open", ["-n", bundle]);
        }

        return (program, arguments);
    }

    /// <summary>Leaves the marker, starts the app again and closes this one. False when it could not be started.</summary>
    public static bool Restart(string markerFile, Action<string, IReadOnlyList<string>> start, Action close, ILogger logger)
    {
        ArgumentNullException.ThrowIfNull(logger);

        // Under the shared runtime's host the program is the host, and the app is its first argument.
        var given = Environment.GetCommandLineArgs();
        var hosted = string.Equals(System.IO.Path.GetFileNameWithoutExtension(Environment.ProcessPath), "dotnet", StringComparison.OrdinalIgnoreCase);

        if (Command(LocalProcess.Platform, Environment.ProcessPath, [.. given.Skip(hosted ? 0 : 1)]) is not { } command)
        {
            return false;
        }

        try
        {
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(markerFile)!);
            File.WriteAllBytes(markerFile, []);
            start(command.Program, command.Arguments);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or ConnectorRefusedException)
        {
            logger.LogWarning("The app could not be started again ({Kind}).", exception.GetType().Name);
            TakeMarker(markerFile, logger);
            return false;
        }

        close();
        return true;
    }

    /// <summary>True, once, when the app was started again from the check panel.</summary>
    public static bool TakeMarker(string markerFile, ILogger logger)
    {
        try
        {
            if (!File.Exists(markerFile))
            {
                return false;
            }

            File.Delete(markerFile);
            return true;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            logger.LogWarning("The note that the app was started again could not be read ({Kind}).", exception.GetType().Name);
            return false;
        }
    }

    #endregion

    #region Private Methods

    // The bundle a program inside "Name.app/Contents/MacOS/" belongs to.
    private static string? Bundle(string program)
    {
        var folder = System.IO.Path.GetDirectoryName(program);

        while (!string.IsNullOrEmpty(folder))
        {
            if (folder.EndsWith(".app", StringComparison.OrdinalIgnoreCase))
            {
                return folder;
            }

            folder = System.IO.Path.GetDirectoryName(folder);
        }

        return null;
    }

    #endregion
}
