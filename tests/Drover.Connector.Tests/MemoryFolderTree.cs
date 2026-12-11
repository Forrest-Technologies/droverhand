namespace Drover.Connector.Tests;

/// <summary>
/// A phone's offered folder held in memory, with a few sample files. It finds a name only among the entries of the
/// folder above, as the system's document tree does, and keeps what was asked so a test can say which names reached
/// it. A file outside <see cref="Outside"/>'s reach is one the test holds apart from the tree, to show a path cannot
/// find it.
/// </summary>
public sealed class MemoryFolderTree : IFolderTree
{
    #region Private Fields

    private readonly Dictionary<string, byte[]> files = [];

    private readonly HashSet<string> folders = [string.Empty];

    #endregion

    #region Constants

    public const string RootName = "Downloads";

    #endregion

    #region Properties

    /// <summary>The folder offered, or null for none.</summary>
    public ConnectorFolderItem? Offered { get; set; } = new(RootName, RootName);

    /// <summary>The names every call was made with, joined with a slash.</summary>
    public List<string> Asked { get; } = [];

    /// <summary>A file the person holds beside the offered folder, which no name can reach.</summary>
    public string Outside { get; } = "secret.txt";

    #endregion

    #region Public Methods

    public MemoryFolderTree With(string path, string content = "")
    {
        files[path] = Encoding.UTF8.GetBytes(content);

        for (var folder = Path.GetDirectoryName(path)?.Replace('\\', '/'); !string.IsNullOrEmpty(folder); folder = Path.GetDirectoryName(folder)?.Replace('\\', '/'))
        {
            folders.Add(folder);
        }

        return this;
    }

    public string? Content(string path) => files.TryGetValue(path, out var bytes) ? Encoding.UTF8.GetString(bytes) : null;

    public bool Has(string path) => files.ContainsKey(path) || folders.Contains(path);

    #endregion

    #region Interface Implementations

    public Task<FolderTreeEntry?> Find(IReadOnlyList<string> path, CancellationToken cancellationToken)
    {
        var key = Key(path);
        return Task.FromResult<FolderTreeEntry?>(
            files.TryGetValue(key, out var bytes) ? new FolderTreeEntry(false, bytes.Length)
            : folders.Contains(key) ? new FolderTreeEntry(true, 0)
            : null);
    }

    public Task<IReadOnlyList<LocalFileEntry>> List(IReadOnlyList<string> path, int limit, CancellationToken cancellationToken)
    {
        var key = Key(path);
        var prefix = key.Length == 0 ? string.Empty : $"{key}/";
        IEnumerable<LocalFileEntry> entries =
        [
            .. folders.Where(folder => folder.Length > prefix.Length && folder.StartsWith(prefix, StringComparison.Ordinal) && !folder[prefix.Length..].Contains('/'))
                .Select(folder => new LocalFileEntry(folder[prefix.Length..], "folder", null)),
            .. files.Where(file => file.Key.StartsWith(prefix, StringComparison.Ordinal) && !file.Key[prefix.Length..].Contains('/'))
                .Select(file => new LocalFileEntry(file.Key[prefix.Length..], "file", file.Value.Length)),
        ];
        return Task.FromResult<IReadOnlyList<LocalFileEntry>>([.. entries.Take(limit)]);
    }

    public Task<byte[]> Read(IReadOnlyList<string> path, int limit, CancellationToken cancellationToken) =>
        Task.FromResult(files[Key(path)].Take(limit).ToArray());

    public Task Write(IReadOnlyList<string> path, byte[] bytes, CancellationToken cancellationToken)
    {
        var key = Key(path);

        for (var length = 1; length < path.Count; length++)
        {
            var parent = string.Join('/', path.Take(length));

            if (files.ContainsKey(parent))
            {
                throw new IOException($"{path[length - 1]} is a file, not a folder.");
            }

            folders.Add(parent);
        }

        files[key] = bytes;
        return Task.CompletedTask;
    }

    #endregion

    #region Private Methods

    private string Key(IReadOnlyList<string> path)
    {
        var key = string.Join('/', path);
        Asked.Add(key);
        return key;
    }

    #endregion
}
