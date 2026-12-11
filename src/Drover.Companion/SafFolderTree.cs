namespace Drover.Companion;

/// <summary>
/// The one folder this phone's person offered, over Android's storage access framework: the person picks it in the
/// system's own folder picker, the system keeps the permission for exactly that folder and what is inside it, and
/// every name below is found among the entries the system lists for the folder above, so no path leads out of the
/// pick. There is no storage permission and no file path: a document is reached by the id the system gave it. The
/// permission is read from the system each time, so a folder the person revoked in Android's settings is no longer
/// offered. <see cref="FolderTreePath"/> has already refused every path that leaves the folder; this class only
/// carries out what is left.
/// </summary>
public sealed class SafFolderTree(Context context, PhoneFolderFile kept) : IFolderTree
{
    #region Private Fields

    private static readonly ILogger log = new AndroidLog();

    #endregion

    #region Constants

    private const string FolderType = Android.Provider.DocumentsContract.Document.MimeTypeDir;

    /// <summary>A name is kept as written: a more exact type could make the system add an ending to it.</summary>
    private const string FileType = "application/octet-stream";

    private static readonly string[] columns =
    [
        Android.Provider.DocumentsContract.Document.ColumnDocumentId,
        Android.Provider.DocumentsContract.Document.ColumnDisplayName,
        Android.Provider.DocumentsContract.Document.ColumnMimeType,
        Android.Provider.DocumentsContract.Document.ColumnSize,
    ];

    #endregion

    #region Properties

    /// <summary>The folder the person picked and Android still allows, or null.</summary>
    public PhoneFolder? Chosen =>
        kept.Read() is { } folder && Resolver.PersistedUriPermissions is { } granted
        && granted.Any(permission => permission is { IsReadPermission: true, IsWritePermission: true } && permission.Uri?.ToString() == folder.Tree)
            ? folder
            : null;

    public ConnectorFolderItem? Offered =>
        Chosen is { } folder ? new ConnectorFolderItem(FolderTreePath.RootName(folder.Name), FolderTreePath.RootName(folder.Name)) : null;

    private ContentResolver Resolver => context.ContentResolver!;

    #endregion

    #region Public Methods

    /// <summary>
    /// Keeps the folder the system's picker returned, and lets go of the one offered before it: a phone offers one.
    /// Returns what was kept, or null when Android would not keep the permission.
    /// </summary>
    public PhoneFolder? Choose(Android.Net.Uri tree)
    {
        Forget();

        try
        {
            Resolver.TakePersistableUriPermission(tree, ActivityFlags.GrantReadUriPermission | ActivityFlags.GrantWriteUriPermission);
            var rootUri = Android.Provider.DocumentsContract.BuildDocumentUriUsingTree(tree, Android.Provider.DocumentsContract.GetTreeDocumentId(tree))
                ?? throw new IOException(PhoneGuide.FolderUnavailableSentence);
            var root = Query(rootUri);
            var folder = new PhoneFolder(tree.ToString()!, FolderTreePath.RootName(root.FirstOrDefault()?.Name));
            return kept.Write(folder) ? folder : null;
        }
        catch (Exception exception) when (exception is Java.Lang.Exception or IOException)
        {
            log.LogWarning(exception, "Android would not keep the chosen folder.");
            return null;
        }
    }

    /// <summary>"Stop offering this folder": Android's permission for it is given back and none is kept.</summary>
    public void Forget()
    {
        if (kept.Read() is { } folder)
        {
            try
            {
                Resolver.ReleasePersistableUriPermission(Android.Net.Uri.Parse(folder.Tree)!, ActivityFlags.GrantReadUriPermission | ActivityFlags.GrantWriteUriPermission);
            }
            catch (Java.Lang.SecurityException exception)
            {
                // Android no longer holds it, which is what was wanted.
                log.LogInformation(exception, "The folder's permission was already given back.");
            }
        }

        kept.Clear();
    }

    #endregion

    #region Interface Implementations

    public Task<FolderTreeEntry?> Find(IReadOnlyList<string> path, CancellationToken cancellationToken) =>
        Run(() => Walk(path) is { } node ? new FolderTreeEntry(node.IsFolder, node.Size) : null, cancellationToken);

    public Task<IReadOnlyList<LocalFileEntry>> List(IReadOnlyList<string> path, int limit, CancellationToken cancellationToken) =>
        Run<IReadOnlyList<LocalFileEntry>>(
            () => Walk(path) is { IsFolder: true } folder
                ? [.. Children(folder.Id).Take(limit).Select(node => new LocalFileEntry(node.Name, node.IsFolder ? "folder" : "file", node.IsFolder ? null : node.Size))]
                : [],
            cancellationToken);

    public Task<byte[]> Read(IReadOnlyList<string> path, int limit, CancellationToken cancellationToken) =>
        Run(
            () =>
            {
                var node = Walk(path) ?? throw new IOException("That file is gone.");
                using var stream = Resolver.OpenInputStream(DocumentUri(node.Id)) ?? throw new IOException(PhoneGuide.FolderUnavailableSentence);
                var buffer = new byte[limit];
                var read = 0;

                while (read < limit && stream.Read(buffer, read, limit - read) is var count and > 0)
                {
                    read += count;
                }

                return buffer[..read];
            },
            cancellationToken);

    public Task Write(IReadOnlyList<string> path, byte[] bytes, CancellationToken cancellationToken) =>
        Run(
            () =>
            {
                var folder = FolderFor([.. path.SkipLast(1)]);
                var name = path[path.Count - 1];
                var existing = Children(folder).FirstOrDefault(node => node.Name == name);
                var file = existing?.Id ?? Create(folder, FileType, name);
                using var stream = Resolver.OpenOutputStream(DocumentUri(file), "wt") ?? throw new IOException(PhoneGuide.FolderUnavailableSentence);
                stream.Write(bytes, 0, bytes.Length);
                stream.Flush();
                return true;
            },
            cancellationToken);

    #endregion

    #region Documents

    private Android.Net.Uri Tree =>
        Android.Net.Uri.Parse(Chosen?.Tree ?? throw new ConnectorRefusedException(FolderTreeJobs.NoFolderSentence))!;

    private Android.Net.Uri DocumentUri(string id) => Android.Provider.DocumentsContract.BuildDocumentUriUsingTree(Tree, id)!;

    /// <summary>The entry the names lead to, found one name at a time among what the system lists, or null.</summary>
    private Node? Walk(IReadOnlyList<string> path)
    {
        var current = Query(DocumentUri(Android.Provider.DocumentsContract.GetTreeDocumentId(Tree)!)).FirstOrDefault();

        foreach (var name in path)
        {
            if (current is not { IsFolder: true })
            {
                return null;
            }

            current = Children(current.Id).FirstOrDefault(node => node.Name == name);
        }

        return current;
    }

    /// <summary>The id of the folder the names lead to, making each one that is missing. A name that is a file stops it.</summary>
    private string FolderFor(IReadOnlyList<string> path)
    {
        var id = Android.Provider.DocumentsContract.GetTreeDocumentId(Tree)!;

        foreach (var name in path)
        {
            var found = Children(id).FirstOrDefault(node => node.Name == name);

            if (found is { IsFolder: false })
            {
                throw new IOException($"{name} is a file, not a folder.");
            }

            id = found?.Id ?? Create(id, FolderType, name);
        }

        return id;
    }

    private string Create(string parent, string type, string name)
    {
        var created = Android.Provider.DocumentsContract.CreateDocument(Resolver, DocumentUri(parent), type, name)
            ?? throw new IOException($"Android would not create {name}.");
        return Android.Provider.DocumentsContract.GetDocumentId(created)!;
    }

    private List<Node> Children(string parent) =>
        Query(Android.Provider.DocumentsContract.BuildChildDocumentsUriUsingTree(Tree, parent)!);

    private List<Node> Query(Android.Net.Uri uri)
    {
        List<Node> nodes = [];
        using var cursor = Resolver.Query(uri, columns, null, null, null);

        while (cursor?.MoveToNext() is true)
        {
            nodes.Add(new Node(
                cursor.GetString(0) ?? string.Empty,
                cursor.GetString(1) ?? string.Empty,
                cursor.GetString(2) == FolderType,
                cursor.IsNull(3) ? 0 : cursor.GetLong(3)));
        }

        return nodes;
    }

    /// <summary>
    /// Does <paramref name="work"/> off the main thread. What Android throws becomes an <see cref="IOException"/> with a
    /// sentence the person can read, which the job answers as an error.
    /// </summary>
    private static Task<T> Run<T>(Func<T> work, CancellationToken cancellationToken) =>
        Task.Run(
            () =>
            {
                try
                {
                    return work();
                }
                catch (Exception exception) when (exception is Java.Lang.SecurityException or Java.Lang.IllegalArgumentException
                    or Java.Lang.IllegalStateException or Java.Lang.UnsupportedOperationException or Java.IO.IOException)
                {
                    throw new IOException(PhoneGuide.FolderUnavailableSentence, exception);
                }
            },
            cancellationToken);

    #endregion

    #region Nested Types

    private sealed record Node(string Id, string Name, bool IsFolder, long Size);

    #endregion
}
