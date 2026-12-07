namespace Drover.Engine.Bots;

/// <summary>Stores and removes space-wide picture and sheet files for a bot look.</summary>
public sealed class BotAvatarService(
    TenantScope scope,
    BotRepository bots,
    FileRepository files,
    IFileStore store,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time,
    ILogger<BotAvatarService> logger)
{
    #region Private Fields

    private const string PictureName = "bot-picture.png";

    private const string SheetName = "bot-sheet.png";

    #endregion

    #region Properties

    private DeploymentPolicy Rules => deployment.Value.Rules;

    #endregion

    #region Public Methods

    public async Task<FileUpload> Upload(
        Guid botId,
        Stream content,
        Guid spaceId,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null)
        {
            return new FileUpload(null, FileProblem.NotFound);
        }

        var source = await Read(content, Rules.MaxFileBytes, cancellationToken);
        if (source is null)
        {
            return RefuseTooLarge();
        }

        var clean = AvatarImage.Clean(source, Rules.MaxFileBytes);
        if (clean.Bytes is not { } bytes)
        {
            return new FileUpload(null, FileProblem.Refused, FileRefusals.InvalidPicture, clean.Refusal);
        }

        return await Store(botId, bytes, PictureName, clean.Edge, clean.Edge, spaceId, userId, cancellationToken);
    }

    public async Task<FileUpload> UploadSheet(
        Guid botId,
        Stream content,
        Guid spaceId,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null)
        {
            return new FileUpload(null, FileProblem.NotFound);
        }

        var source = await Read(content, Rules.MaxFileBytes, cancellationToken);
        if (source is null)
        {
            return RefuseTooLarge();
        }

        var clean = SheetImage.Clean(source, Rules.MaxFileBytes);
        if (clean.Bytes is not { } bytes)
        {
            return new FileUpload(null, FileProblem.Refused, FileRefusals.InvalidPicture, clean.Refusal);
        }

        return await Store(botId, bytes, SheetName, clean.Width, clean.Height, spaceId, userId, cancellationToken);
    }

    /// <summary>Stores an accepted picture the server already checked, and returns its file.</summary>
    public Task<FileUpload> StorePicture(
        Guid botId,
        byte[] bytes,
        int edge,
        Guid spaceId,
        Guid userId,
        CancellationToken cancellationToken) =>
        Store(botId, bytes, PictureName, edge, edge, spaceId, userId, cancellationToken);

    /// <summary>Stores an accepted animation sheet the server already wrote, and returns its file.</summary>
    public Task<FileUpload> StoreSheet(
        Guid botId,
        byte[] bytes,
        int width,
        int height,
        Guid spaceId,
        Guid userId,
        CancellationToken cancellationToken) =>
        Store(botId, bytes, SheetName, width, height, spaceId, userId, cancellationToken);

    public async Task<bool> Remove(Guid botId, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var bot = await bots.GetBotForUpdate(botId, cancellationToken);
        if (bot is null)
        {
            return false;
        }

        if (bot.Avatar.FileId is not { } fileId)
        {
            await work.Commit(cancellationToken);
            return true;
        }

        bot.Avatar = bot.Avatar with { FileId = null };
        if (!await bots.AvatarUsedByAnotherBot(botId, fileId, cancellationToken)
            && !await bots.AvatarSheetUsesFile(fileId, cancellationToken)
            && await files.FindFile(fileId, cancellationToken) is { BotId: not null } file)
        {
            files.Remove(file);
            await files.ReleaseBytes(file.SpaceId, file.Size, cancellationToken);
        }

        await work.Commit(cancellationToken);
        return true;
    }

    public async Task<bool> RemoveAnimation(Guid botId, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var bot = await bots.GetBotForUpdate(botId, cancellationToken);
        if (bot is null)
        {
            return false;
        }

        if (bot.Avatar.SheetFileId is not { } fileId)
        {
            await work.Commit(cancellationToken);
            return true;
        }

        bot.Avatar = bot.Avatar with { SheetFileId = null, Sheet = null };
        if (!await bots.AvatarSheetUsedByAnotherBot(botId, fileId, cancellationToken)
            && !await bots.AvatarUsesFile(fileId, cancellationToken)
            && await files.FindFile(fileId, cancellationToken) is { BotId: not null } file)
        {
            files.Remove(file);
            await files.ReleaseBytes(file.SpaceId, file.Size, cancellationToken);
        }

        await work.Commit(cancellationToken);
        return true;
    }

    public async Task<bool> RemoveUpload(
        Guid botId,
        Guid fileId,
        CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        if (await bots.FindBot(botId, cancellationToken) is null
            || await files.FindFile(fileId, cancellationToken) is not { BotId: var owner } file
            || owner != botId
            || await bots.AvatarUsesFile(fileId, cancellationToken)
            || await bots.AvatarSheetUsesFile(fileId, cancellationToken))
        {
            return false;
        }

        files.Remove(file);
        await files.ReleaseBytes(file.SpaceId, file.Size, cancellationToken);
        await work.Commit(cancellationToken);
        return true;
    }

    #endregion

    #region Private Methods

    private async Task<FileUpload> Store(
        Guid botId,
        byte[] bytes,
        string name,
        int width,
        int height,
        Guid spaceId,
        Guid userId,
        CancellationToken cancellationToken)
    {
        var id = Guid.CreateVersion7();
        var key = FileStorageKeys.For(spaceId, id);
        try
        {
            await using var copy = new MemoryStream(bytes, writable: false);
            await store.Save(spaceId, key, copy, cancellationToken);
        }
        catch (FileStorageUnavailableException failure)
        {
            logger.LogWarning(failure, "A look file for bot {BotId} could not be stored", botId);
            return new FileUpload(
                null,
                FileProblem.Refused,
                FileRefusals.StorageUnavailable,
                "DroverHand could not store this picture. Contact the server administrator.");
        }
        catch
        {
            await store.Delete(spaceId, key, CancellationToken.None);
            throw;
        }

        try
        {
            StoredFile? file = null;
            FileUpload? refused = null;
            await using (var work = await scope.Begin(cancellationToken))
            {
                if (await bots.FindBot(botId, cancellationToken) is null)
                {
                    refused = new FileUpload(null, FileProblem.NotFound);
                }
                else if (!await files.ReserveBytes(
                    spaceId,
                    bytes.Length,
                    Rules.MaxSpaceFileMegabytes * 1024L * 1024,
                    cancellationToken))
                {
                    refused = new FileUpload(
                        null,
                        FileProblem.Refused,
                        FileRefusals.SpaceFull,
                        FileWords.SpaceFull(Rules.MaxSpaceFileMegabytes));
                }
                else
                {
                    file = new StoredFile
                    {
                        Id = id,
                        SpaceId = spaceId,
                        AudienceUserId = Audience.Everyone,
                        StorageKey = key,
                        BotId = botId,
                        Name = name,
                        ContentType = "image/png",
                        Size = bytes.Length,
                        Sha256 = Convert.ToHexStringLower(SHA256.HashData(bytes)),
                        CreatedByUserId = userId,
                        Width = width,
                        Height = height,
                        CreatedAt = time.GetUtcNow(),
                    };
                    files.Add(file);
                    await work.Commit(cancellationToken);
                }
            }

            if (refused is not null)
            {
                await store.Delete(spaceId, key, CancellationToken.None);
                return refused;
            }

            logger.LogInformation("Stored look file {FileId} for bot {BotId}", id, botId);
            return new FileUpload(file!);
        }
        catch
        {
            await store.Delete(spaceId, key, CancellationToken.None);
            throw;
        }
    }

    private async Task<Bot?> FindBot(Guid botId, CancellationToken cancellationToken)
    {
        await using var check = await scope.Begin(cancellationToken);
        var bot = await bots.FindBot(botId, cancellationToken);
        await check.Commit(cancellationToken);
        return bot;
    }

    private FileUpload RefuseTooLarge() =>
        new(
            null,
            FileProblem.Refused,
            FileRefusals.TooLarge,
            FileWords.TooLarge(null, Rules.MaxFileBytes));

    private static async Task<byte[]?> Read(
        Stream source,
        int maxBytes,
        CancellationToken cancellationToken)
    {
        using var held = new MemoryStream(Math.Min(maxBytes, 1024 * 1024));
        var buffer = new byte[81920];
        var total = 0;

        while (true)
        {
            var read = await source.ReadAsync(
                buffer.AsMemory(0, Math.Min(buffer.Length, maxBytes + 1 - total)),
                cancellationToken);
            if (read == 0)
            {
                return held.ToArray();
            }

            total += read;
            if (total > maxBytes)
            {
                return null;
            }

            await held.WriteAsync(buffer.AsMemory(0, read), cancellationToken);
        }
    }

    #endregion
}
