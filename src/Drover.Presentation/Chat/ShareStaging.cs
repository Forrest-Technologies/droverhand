namespace Drover.Ui.Chat;

/// <summary>
/// One item another app shared, opened when staging reaches it. The platform keeps where the item lives and how to
/// read it, and says with an <see cref="IOException"/> that it cannot.
/// </summary>
public sealed record ShareItem(Func<ShareItemContent> Open);

/// <summary>What a shared item holds once it opens: its name, and its bytes from the start.</summary>
public sealed record ShareItemContent(string Name, Stream Bytes);

/// <summary>
/// Copies what another app shared into a folder of the app's own, one item at a time. An item that cannot be read is
/// left out and counted, so the rest of the share still arrives. A copy stops one byte past the server's file limit,
/// so no file larger than the server takes is ever written whole.
/// </summary>
public static class ShareStaging
{
    #region Public Methods

    /// <summary>
    /// Copies each item under <paramref name="root"/>, a folder of its own, and answers what the share holds. The
    /// limit is the server's largest file, or nothing when no rules have been read yet, which copies the item whole
    /// and leaves the server to refuse it.
    /// </summary>
    public static SharedDraft Stage(
        string text,
        IReadOnlyList<ShareItem> items,
        DirectoryInfo root,
        long? maxBytes,
        ILogger logger)
    {
        List<IPickedFile> files = [];
        var unreadable = 0;

        foreach (var item in items)
        {
            if (Staged(item, root, maxBytes, logger) is { } file)
            {
                files.Add(file);
            }
            else
            {
                unreadable++;
            }
        }

        return new SharedDraft(text, files, unreadable, items.Count);
    }

    #endregion

    #region Private Methods

    // One item's copy, in a folder of its own so releasing it takes nothing else. A failure here leaves only this
    // item out: its folder, and any part of a copy in it, is removed before the next item starts.
    private static IPickedFile? Staged(ShareItem item, DirectoryInfo root, long? maxBytes, ILogger logger)
    {
        var folder = new DirectoryInfo(System.IO.Path.Combine(root.FullName, Guid.NewGuid().ToString("N")));

        try
        {
            folder.Create();
            var content = item.Open();
            using var source = content.Bytes;
            var name = SafeName(content.Name);
            var path = System.IO.Path.Combine(folder.FullName, name);
            bool tooLarge;

            using (var target = File.Create(path))
            {
                tooLarge = Copy(source, target, maxBytes);
            }

            if (!tooLarge)
            {
                return new StagedFile(new FileInfo(path), logger);
            }

            // A chip refuses an oversized file from its name alone, so the copy is never kept: the read stopped one
            // byte past the limit, and everything it read is removed here. The real size is not known, so none is
            // reported; opening the file refuses it as too large, which is what the chip says.
            Remove(folder, logger);
            return new OversizedFile(name);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            // The person is told how many items were left out; the log keeps why, without ever naming the item. Any
            // failure of one item leaves only that item out: a hostile name, path or metadata must never drop the
            // whole share, so everything short of a cancellation is caught here.
            logger.LogWarning(exception, "A shared item could not be read, so it was left out of the share");
            Remove(folder, logger);
            return null;
        }
    }

    // Reads at most one byte past the limit. True when the source has more than the limit holds.
    private static bool Copy(Stream source, Stream target, long? maxBytes)
    {
        if (maxBytes is not { } limit)
        {
            source.CopyTo(target);
            return false;
        }

        var buffer = ArrayPool<byte>.Shared.Rent(81920);
        try
        {
            long written = 0;
            while (written <= limit)
            {
                var read = source.Read(buffer, 0, (int)Math.Min(buffer.Length, limit + 1 - written));
                if (read == 0)
                {
                    return false;
                }

                target.Write(buffer, 0, read);
                written += read;
            }

            return true;
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
    }

    // The name comes from the other app. Only its last part is used, inside a folder of this item's own.
    private static string SafeName(string name) =>
        System.IO.Path.GetFileName(name.Replace('\\', '/')) is { Length: > 0 } leaf && leaf is not ("." or "..")
            ? leaf
            : "Shared file";

    private static void Remove(DirectoryInfo folder, ILogger logger)
    {
        try
        {
            if (folder.Exists)
            {
                folder.Delete(recursive: true);
            }
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            // It is in the app's own cache, and the next share or start of the app tries again.
            logger.LogWarning(exception, "A failed shared item's folder could not be removed");
        }
    }

    #endregion

    #region Nested Types

    // Each copy lives in a folder of its own. Releasing it removes that folder, which the inbox does when the share
    // is dropped because the person or the server changed.
    private sealed class StagedFile(FileInfo file, ILogger logger) : IPickedFile, IDisposable
    {
        #region Properties

        public string Name => file.Name;

        public long Size => file.Length;

        #endregion

        #region Interface Implementations

        public Task<Stream> OpenRead(long maxBytes, CancellationToken cancellationToken) =>
            Task.FromResult<Stream>(file.OpenRead());

        public void Dispose()
        {
            try
            {
                if (file.Directory is { Exists: true } folder)
                {
                    folder.Delete(recursive: true);
                }
            }
            catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
            {
                logger.LogWarning(exception, "A staged copy of a shared file could not be removed");
            }
        }

        #endregion
    }

    // A file larger than the server takes, which holds no bytes of its own. Its real size is not known, so it reports
    // none rather than a size the code invented; opening it refuses the file as too large, so the chip says so and it
    // is never sent.
    private sealed record OversizedFile(string Name) : IPickedFile
    {
        #region Properties

        public long Size => 0;

        #endregion

        #region Interface Implementations

        public Task<Stream> OpenRead(long maxBytes, CancellationToken cancellationToken) =>
            throw new DroverApiException(
                HttpStatusCode.RequestEntityTooLarge,
                "A shared file larger than the server takes is not read.")
            {
                Refusal = FileRefusals.TooLarge,
            };

        #endregion
    }

    #endregion
}
