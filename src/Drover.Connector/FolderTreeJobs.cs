namespace Drover.Connector;

/// <summary>
/// The file jobs of a phone, which reach one folder through <see cref="IFolderTree"/> and nothing else: a path
/// goes through <see cref="FolderTreePath"/> first, so a job cannot name a place outside the folder the person
/// picked. The limits and the results are those of <see cref="LocalJobs"/> on a computer.
/// </summary>
public sealed class FolderTreeJobs(IFolderTree tree)
{
    #region Constants

    /// <summary>What a bot is told with no folder offered. The button's words are <c>PhoneGuide.ChooseFolderWords</c>.</summary>
    public const string NoFolderSentence =
        "No folder is offered on this computer. On this phone, open the DroverHand Companion app and press Choose folder.";

    #endregion

    #region Public Methods

    public async Task<LocalJobOutcome> ListFiles(LocalPathJob job, CancellationToken cancellationToken)
    {
        var root = Root();

        if (string.IsNullOrWhiteSpace(job.Path))
        {
            return LocalJobs.Ok(new LocalListFilesResult(null, [new LocalFileEntry(root.Name, "folder", null)], false));
        }

        var names = FolderTreePath.Names(job.Path, root.Name);

        if (await tree.Find(names, cancellationToken) is not { IsFolder: true })
        {
            return LocalJobs.Error($"There is no folder at {job.Path}.");
        }

        var entries = await tree.List(names, ConnectorLimits.MaxListEntries + 1, cancellationToken);
        return LocalJobs.Ok(new LocalListFilesResult(
            FolderTreePath.Shown(root.Name, names),
            [.. entries.Take(ConnectorLimits.MaxListEntries).OrderBy(entry => entry.Name, StringComparer.Ordinal)],
            entries.Count > ConnectorLimits.MaxListEntries));
    }

    public async Task<LocalJobOutcome> ReadFile(LocalPathJob job, CancellationToken cancellationToken)
    {
        var root = Root();
        var names = FolderTreePath.Names(job.Path, root.Name);

        if (await tree.Find(names, cancellationToken) is not { IsFolder: false } file)
        {
            return LocalJobs.Error($"There is no file at {job.Path}.");
        }

        if (file.Size > ConnectorLimits.MaxFileBytes)
        {
            return LocalJobs.Error(LocalJobs.TooLargeSentence);
        }

        var bytes = await tree.Read(names, ConnectorLimits.MaxFileBytes + 1, cancellationToken);

        if (bytes.Length > ConnectorLimits.MaxFileBytes)
        {
            return LocalJobs.Error(LocalJobs.TooLargeSentence);
        }

        var text = LocalJobs.TextOf(bytes);
        return LocalJobs.Ok(new LocalReadFileResult(FolderTreePath.Shown(root.Name, names), text, bytes.LongLength, Binary: text is null));
    }

    public async Task<LocalJobOutcome> WriteFile(LocalWriteFileJob job, CancellationToken cancellationToken)
    {
        var root = Root();
        var bytes = Encoding.UTF8.GetBytes(job.Content);

        if (bytes.Length > ConnectorLimits.MaxFileBytes)
        {
            return LocalJobs.Error(LocalJobs.TooLargeSentence);
        }

        var names = FolderTreePath.Names(job.Path, root.Name);

        if (names.Count == 0 || await tree.Find(names, cancellationToken) is { IsFolder: true })
        {
            return LocalJobs.Error($"{job.Path} is a folder.");
        }

        await tree.Write(names, bytes, cancellationToken);
        return LocalJobs.Ok(new LocalWriteFileResult(FolderTreePath.Shown(root.Name, names), bytes.LongLength));
    }

    #endregion

    #region Private Methods

    private ConnectorFolderItem Root() => tree.Offered ?? throw new ConnectorRefusedException(NoFolderSentence);

    #endregion
}
