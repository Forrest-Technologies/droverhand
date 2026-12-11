namespace Drover.Connector;

/// <summary>What one entry of an offered folder is: a folder, or a file of <paramref name="Size"/> bytes.</summary>
public sealed record FolderTreeEntry(bool IsFolder, long Size);


/// <summary>
/// The one folder a phone's person offered, which the system hands an app as a tree of documents and not as paths of
/// a file system, so <see cref="FolderGuard"/> cannot hold it. Every member takes a path as the names below the
/// offered folder, already checked by <see cref="FolderTreePath"/>: no empty name, no <c>.</c> or <c>..</c>, nothing
/// that names a place outside. An implementation finds each name among the entries the system lists for the folder
/// above it, so a path can only reach what the person's pick contains. The Android companion implements it over the
/// system's document tree; a test implements it in memory, as <see cref="IScreen"/> is.
/// </summary>
public interface IFolderTree
{
    /// <summary>The folder as the server is told of it, or null when none is offered or the system no longer allows it.</summary>
    ConnectorFolderItem? Offered { get; }

    /// <summary>The entry at <paramref name="path"/>, or null when there is none. An empty path is the offered folder.</summary>
    Task<FolderTreeEntry?> Find(IReadOnlyList<string> path, CancellationToken cancellationToken);

    /// <summary>At most <paramref name="limit"/> entries directly inside the folder at <paramref name="path"/>, by name.</summary>
    Task<IReadOnlyList<LocalFileEntry>> List(IReadOnlyList<string> path, int limit, CancellationToken cancellationToken);

    /// <summary>The first <paramref name="limit"/> bytes of the file at <paramref name="path"/>.</summary>
    Task<byte[]> Read(IReadOnlyList<string> path, int limit, CancellationToken cancellationToken);

    /// <summary>
    /// Replaces the file at <paramref name="path"/> with <paramref name="bytes"/>, or creates it and the folders above
    /// it. Throws <see cref="IOException"/> with a sentence for the person when a name on the way is a file.
    /// </summary>
    Task Write(IReadOnlyList<string> path, byte[] bytes, CancellationToken cancellationToken);
}
