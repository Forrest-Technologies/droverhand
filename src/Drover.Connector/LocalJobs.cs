namespace Drover.Connector;

/// <summary>
/// What a job returns to the server: its result, whether it is an error, and for a look at the screen its picture as
/// PNG bytes, which travel beside the result and are kept nowhere on this computer.
/// </summary>
public sealed record LocalJobOutcome(JsonElement Result, bool IsError, byte[]? Picture = null);

/// <summary>
/// Does one job on the person's own computer: runs a command, reads, writes or lists a file, always through
/// <see cref="FolderGuard"/> for paths, hands a prompt to an agent program through <see cref="AcpAgents"/>, or hands
/// a screen job to <see cref="ScreenJobs"/> when this computer offers its screen. A phone hands <paramref name="tree"/>
/// in place of paths: its file jobs reach only the one folder its person offered, through
/// <see cref="FolderTreeJobs"/>, and it has no shell. An unknown kind gets an error result, never silence.
/// </summary>
public sealed class LocalJobs(
    FolderGuard guard,
    AcpAgents? agents = null,
    ScreenJobs? screen = null,
    ScreenCaller? caller = null,
    IFolderTree? tree = null)
{
    #region Private Fields

    private readonly FolderTreeJobs? trees = tree is null ? null : new FolderTreeJobs(tree);

    #endregion

    #region Constants

    public const string NoShellSentence = "A shell is not offered on an Android phone.";

    public const string TooLargeSentence = "That file is larger than one mebibyte, so it cannot be read or written this way.";

    #endregion

    #region Public Methods

    /// <summary>
    /// Does the job of <paramref name="kind"/>. <paramref name="output"/> receives a command's output as it comes,
    /// by stream. A refusal or a file system error is an error result with its sentence.
    /// </summary>
    public async Task<LocalJobOutcome> Do(
        string kind,
        JsonElement request,
        Func<string, string, Task> output,
        CancellationToken cancellationToken)
    {
        try
        {
            return kind switch
            {
                ConnectorJobKinds.Run when trees is not null => Error(NoShellSentence),
                ConnectorJobKinds.Agent when trees is not null => Error(AcpAgents.NoAgentSentence),
                ConnectorJobKinds.ReadFile when trees is not null => await trees.ReadFile(Read<LocalPathJob>(request), cancellationToken),
                ConnectorJobKinds.WriteFile when trees is not null => await trees.WriteFile(Read<LocalWriteFileJob>(request), cancellationToken),
                ConnectorJobKinds.ListFiles when trees is not null => await trees.ListFiles(Read<LocalPathJob>(request), cancellationToken),
                ConnectorJobKinds.Run => await RunCommand(Read<LocalRunJob>(request), output, cancellationToken),
                ConnectorJobKinds.ReadFile => await ReadFile(Read<LocalPathJob>(request), cancellationToken),
                ConnectorJobKinds.WriteFile => await WriteFile(Read<LocalWriteFileJob>(request), cancellationToken),
                ConnectorJobKinds.ListFiles => ListFiles(Read<LocalPathJob>(request)),
                ConnectorJobKinds.Agent => await Agent(Read<LocalAgentJob>(request), output, cancellationToken),
                _ when ScreenJobs.IsScreenJob(kind) => screen is null || caller is null
                    ? Error(ScreenJobs.NoScreenSentence)
                    : await screen.Do(kind, request, caller, cancellationToken),
                _ => Error($"This connector does not do {kind} jobs. Update the connector on this computer."),
            };
        }
        catch (ConnectorRefusedException refusal)
        {
            return Error(refusal.Message);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException)
        {
            return Error(exception.Message);
        }
    }

    #endregion

    #region Jobs

    private async Task<LocalJobOutcome> RunCommand(LocalRunJob job, Func<string, string, Task> output, CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(job.Command) || job.Command.Length > ConnectorLimits.MaxCommandCharacters)
        {
            return Error($"A command is needed, at most {ConnectorLimits.MaxCommandCharacters} characters long.");
        }

        var folder = guard.ResolveFolder(job.Folder);
        var timeout = job.TimeoutSeconds is <= 0 or int.MaxValue ? Timeout.InfiniteTimeSpan : TimeSpan.FromSeconds(job.TimeoutSeconds);
        var result = await LocalProcess.RunCommand(job.Command, folder, timeout, output, cancellationToken);
        return Ok(new LocalRunResult(result.ExitStatus, result.TimedOut, LocalProcess.Platform));
    }

    private async Task<LocalJobOutcome> Agent(LocalAgentJob job, Func<string, string, Task> output, CancellationToken cancellationToken) =>
        agents is null
            ? Error(AcpAgents.NoAgentSentence)
            : await agents.Prompt(job, guard.ResolveFolder(job.Folder), output, cancellationToken);

    private async Task<LocalJobOutcome> ReadFile(LocalPathJob job, CancellationToken cancellationToken)
    {
        var path = guard.Resolve(job.Path ?? string.Empty);
        var file = new FileInfo(path);

        if (!file.Exists)
        {
            return Error($"There is no file at {job.Path}.");
        }

        if (file.Length > ConnectorLimits.MaxFileBytes)
        {
            return Error(TooLargeSentence);
        }

        var bytes = await File.ReadAllBytesAsync(path, cancellationToken);
        var text = TextOf(bytes);
        return Ok(new LocalReadFileResult(path, text, bytes.LongLength, Binary: text is null));
    }

    private async Task<LocalJobOutcome> WriteFile(LocalWriteFileJob job, CancellationToken cancellationToken)
    {
        var bytes = Encoding.UTF8.GetBytes(job.Content);

        if (bytes.Length > ConnectorLimits.MaxFileBytes)
        {
            return Error(TooLargeSentence);
        }

        var path = guard.Resolve(job.Path, write: true);

        if (Directory.Exists(path))
        {
            return Error($"{job.Path} is a folder.");
        }

        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        await File.WriteAllBytesAsync(path, bytes, cancellationToken);
        return Ok(new LocalWriteFileResult(path, bytes.LongLength));
    }

    private LocalJobOutcome ListFiles(LocalPathJob job)
    {
        if (string.IsNullOrWhiteSpace(job.Path))
        {
            return Ok(new LocalListFilesResult(null, [.. guard.Folders.Select(folder => new LocalFileEntry(folder.Path, "folder", null))], false));
        }

        var path = guard.Resolve(job.Path);

        if (!Directory.Exists(path))
        {
            return Error($"There is no folder at {job.Path}.");
        }

        var options = new EnumerationOptions { IgnoreInaccessible = true, AttributesToSkip = 0, RecurseSubdirectories = false };
        var entries = new DirectoryInfo(path).EnumerateFileSystemInfos("*", options)
            .Take(ConnectorLimits.MaxListEntries + 1)
            .Select(Entry)
            .ToList();
        var truncated = entries.Count > ConnectorLimits.MaxListEntries;
        return Ok(new LocalListFilesResult(
            path,
            [.. entries.Take(ConnectorLimits.MaxListEntries).OrderBy(entry => entry.Name, StringComparer.Ordinal)],
            truncated));
    }

    #endregion

    #region Private Methods

    private static T Read<T>(JsonElement request) =>
        request.Deserialize<T>() ?? throw new ConnectorRefusedException("The job came without what it needs.");

    private static LocalFileEntry Entry(FileSystemInfo info) =>
        info.LinkTarget is not null ? new LocalFileEntry(info.Name, "link", null)
        : info is FileInfo file ? new LocalFileEntry(info.Name, "file", file.Length)
        : new LocalFileEntry(info.Name, "folder", null);

    /// <summary>The bytes as text, or null when they are not UTF-8 text.</summary>
    internal static string? TextOf(byte[] bytes) =>
        Array.IndexOf(bytes, (byte)0) < 0 && Utf8.IsValid(bytes) ? Encoding.UTF8.GetString(bytes) : null;

    internal static LocalJobOutcome Ok<T>(T result) => new(JsonSerializer.SerializeToElement(result), false);

    internal static LocalJobOutcome Error(string sentence) => new(JsonSerializer.SerializeToElement(new LocalJobError(sentence)), true);

    #endregion
}
