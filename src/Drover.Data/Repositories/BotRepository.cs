namespace Drover.Data.Repositories;

/// <summary>Bots as rows, with the closure rows that place each one in the tree. Runs inside the caller's tenant scope.</summary>
public sealed class BotRepository(DroverDbContext db)
{
    #region Private Fields

    // Mixed into the advisory lock key so it cannot collide with another lock taken on the same space.
    private const long TreeLockSeed = 0x44524F56_45520005;

    #endregion

    #region Public Methods

    public Task<Bot?> FindBot(Guid id, CancellationToken cancellationToken) =>
        db.Bots.AsNoTracking().SingleOrDefaultAsync(bot => bot.Id == id, cancellationToken);

    /// <summary>The bot when a person may start a normal conversation with it in this tenant.</summary>
    public Task<Bot?> FindMessageableBot(Guid id, CancellationToken cancellationToken) =>
        db.Bots.AsNoTracking().SingleOrDefaultAsync(
            bot => bot.Id == id && bot.Status == BotStatus.Active,
            cancellationToken);

    /// <summary>Every bot of the space that has not been removed, by name.</summary>
    public Task<List<Bot>> ListBots(CancellationToken cancellationToken) =>
        db.Bots.AsNoTracking()
            .Where(bot => bot.Status != BotStatus.Removed)
            .OrderBy(bot => bot.Name)
            .ThenBy(bot => bot.Id)
            .ToListAsync(cancellationToken);

    /// <summary>Every bot of the space, removed ones too, for figures that outlive the bot they were made by.</summary>
    public Task<List<Bot>> ListBotsWithRemoved(CancellationToken cancellationToken) =>
        db.Bots.AsNoTracking().ToListAsync(cancellationToken);

    /// <summary>The bot, tracked, so that a change to it is saved when the scope commits.</summary>
    public Task<Bot?> GetBotForUpdate(Guid id, CancellationToken cancellationToken) =>
        db.Bots.SingleOrDefaultAsync(bot => bot.Id == id && bot.Status != BotStatus.Removed, cancellationToken);

    public Task<bool> HandleExists(string handle, CancellationToken cancellationToken) =>
        db.Bots.AnyAsync(bot => bot.Handle == handle, cancellationToken);

    /// <summary>Whether a bot other than this one holds the handle.</summary>
    public Task<bool> HandleExists(string handle, Guid exceptBotId, CancellationToken cancellationToken) =>
        db.Bots.AnyAsync(bot => bot.Handle == handle && bot.Id != exceptBotId, cancellationToken);

    /// <summary>How many of these ids name a bot of this space that has not been removed.</summary>
    public Task<int> CountBots(IReadOnlyCollection<Guid> ids, CancellationToken cancellationToken) =>
        db.Bots.CountAsync(bot => ids.Contains(bot.Id) && bot.Status != BotStatus.Removed, cancellationToken);

    public Task<bool> AvatarFileExists(Guid fileId, CancellationToken cancellationToken) =>
        db.Files.AnyAsync(
            file => file.Id == fileId
                && file.BotId != null
                && (file.ContentType == "image/png"
                    || file.ContentType == "image/jpeg"
                    || file.ContentType == "image/webp")
                && file.Width == file.Height
                && file.Width > 0,
            cancellationToken);

    public Task<bool> FileExists(Guid fileId, CancellationToken cancellationToken) =>
        db.Files.AnyAsync(file => file.Id == fileId, cancellationToken);

    public Task<bool> AvatarUsedByAnotherBot(Guid botId, Guid fileId, CancellationToken cancellationToken) =>
        db.Bots.AnyAsync(bot => bot.Id != botId && bot.Avatar.FileId == fileId, cancellationToken);

    public Task<bool> AvatarUsesFile(Guid fileId, CancellationToken cancellationToken) =>
        db.Bots.AnyAsync(bot => bot.Avatar.FileId == fileId, cancellationToken);

    public Task<bool> AvatarSheetUsedByAnotherBot(Guid botId, Guid fileId, CancellationToken cancellationToken) =>
        db.Bots.AnyAsync(bot => bot.Id != botId && bot.Avatar.SheetFileId == fileId, cancellationToken);

    public Task<bool> AvatarSheetUsesFile(Guid fileId, CancellationToken cancellationToken) =>
        db.Bots.AnyAsync(bot => bot.Avatar.SheetFileId == fileId, cancellationToken);

    /// <summary>A file of this space that belongs to a bot's look, with its size, or null.</summary>
    public Task<StoredFile?> FindBotFile(Guid fileId, CancellationToken cancellationToken) =>
        db.Files.AsNoTracking().SingleOrDefaultAsync(
            file => file.Id == fileId && file.BotId != null,
            cancellationToken);

    /// <summary>The bot that holds this handle, if it has not been removed.</summary>
    public Task<Bot?> FindBotByHandle(string handle, CancellationToken cancellationToken) =>
        db.Bots.AsNoTracking().SingleOrDefaultAsync(bot => bot.Handle == handle && bot.Status != BotStatus.Removed, cancellationToken);

    /// <summary>
    /// The bot and every bot above it that has not been removed, each with its distance and sandbox policy: what
    /// decides which sandbox the bot works in.
    /// </summary>
    public async Task<List<SandboxPathEntry>> ListSandboxPath(Guid botId, CancellationToken cancellationToken)
    {
        var path = await db.BotAncestors.AsNoTracking()
            .Where(row => row.DescendantBotId == botId)
            .Join(
                db.Bots.Where(bot => bot.Status != BotStatus.Removed),
                row => row.AncestorBotId,
                bot => bot.Id,
                (row, bot) => new { bot.Id, row.Distance, bot.SandboxPolicy })
            .OrderBy(entry => entry.Distance)
            .ToListAsync(cancellationToken);
        return [.. path.Select(entry => new SandboxPathEntry(entry.Id, entry.Distance, entry.SandboxPolicy))];
    }

    /// <summary>
    /// The approval level each bot above this one chose, nearest first, null for one that follows its space. A removed
    /// bot's level still counts: it can only make the bots beneath it stricter.
    /// </summary>
    public Task<List<ApprovalLevel?>> ListAncestorApprovalLevels(Guid botId, CancellationToken cancellationToken) =>
        db.BotAncestors.AsNoTracking()
            .Where(row => row.DescendantBotId == botId && row.Distance > 0)
            .Join(db.Bots, row => row.AncestorBotId, bot => bot.Id, (row, bot) => new { row.Distance, bot.ApprovalLevel })
            .OrderBy(entry => entry.Distance)
            .Select(entry => entry.ApprovalLevel)
            .ToListAsync(cancellationToken);

    /// <summary>The bots this bot's sandbox is shared with. A removed bot shares nothing, whatever rows remain.</summary>
    public Task<List<Guid>> ListSandboxShares(Guid botId, CancellationToken cancellationToken) =>
        db.BotSandboxShares.AsNoTracking()
            .Where(share => share.BotId == botId)
            .Where(share => db.Bots.Any(bot => bot.Id == share.SharedWithBotId && bot.Status != BotStatus.Removed))
            .OrderBy(share => share.SharedWithBotId)
            .Select(share => share.SharedWithBotId)
            .ToListAsync(cancellationToken);

    /// <summary>Ends every sandbox share the bot gives or was given. A removed bot has no sandbox to share.</summary>
    public async Task RemoveSandboxSharesOf(Guid botId, CancellationToken cancellationToken) =>
        db.BotSandboxShares.RemoveRange(
            await db.BotSandboxShares.Where(share => share.BotId == botId || share.SharedWithBotId == botId).ToListAsync(cancellationToken));

    /// <summary>Makes the bots a sandbox is shared with exactly these, adding and removing only what differs.</summary>
    public async Task ReplaceSandboxShares(Guid botId, IReadOnlyCollection<Guid> sharedWith, CancellationToken cancellationToken)
    {
        var stored = await db.BotSandboxShares.Where(share => share.BotId == botId).ToListAsync(cancellationToken);
        db.BotSandboxShares.RemoveRange(stored.Where(share => !sharedWith.Contains(share.SharedWithBotId)));

        foreach (var id in sharedWith.Where(id => stored.TrueForAll(share => share.SharedWithBotId != id)))
        {
            db.BotSandboxShares.Add(new BotSandboxShare { BotId = botId, SharedWithBotId = id });
        }
    }

    /// <summary>
    /// The bot, tracked and locked until the transaction ends, or null when there is none or it was removed. Adding a
    /// bot beneath it takes this lock first, so two additions count its children one after the other.
    /// </summary>
    public async Task<Bot?> LockBot(Guid id, CancellationToken cancellationToken) =>
        (await db.Bots.FromSql($"SELECT * FROM bots WHERE id = {id} FOR UPDATE").ToListAsync(cancellationToken))
            .SingleOrDefault(bot => bot.Status != BotStatus.Removed);

    /// <summary>
    /// Makes changes to the shape of one space's bot tree take turns until the transaction ends: adding a bot, and
    /// removing one with what is beneath it. So two additions count the space's bots one after the other, and a bot
    /// is never added beneath a branch that is being removed or moved. Spaces never wait on each other.
    /// </summary>
    public Task LockTree(CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text, {TreeLockSeed}))",
            cancellationToken);

    /// <summary>How many bots of the space have not been removed.</summary>
    public Task<int> CountLiveBots(CancellationToken cancellationToken) =>
        db.Bots.CountAsync(bot => bot.Status != BotStatus.Removed, cancellationToken);

    /// <summary>The bots directly beneath this one that have not been removed, by name.</summary>
    public Task<List<Bot>> ListChildren(Guid parentId, CancellationToken cancellationToken) =>
        db.Bots.AsNoTracking()
            .Where(bot => bot.ParentBotId == parentId && bot.Status != BotStatus.Removed)
            .OrderBy(bot => bot.Name)
            .ThenBy(bot => bot.Id)
            .ToListAsync(cancellationToken);

    /// <summary>Every bot beneath this one, at any depth, that has not been removed, tracked: nearest first.</summary>
    public Task<List<Bot>> ListDescendantsForUpdate(Guid botId, CancellationToken cancellationToken) =>
        db.Bots
            .Where(bot => bot.Status != BotStatus.Removed)
            .Where(bot => db.BotAncestors.Any(row => row.AncestorBotId == botId && row.DescendantBotId == bot.Id && row.Distance > 0))
            .OrderBy(bot => bot.Depth)
            .ThenBy(bot => bot.Id)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// Moves a bot and everything beneath it one level up, from beneath <paramref name="formerParentId"/> to beneath
    /// that bot's own parent, or to the top when <paramref name="newParentId"/> is null. Every bot of the branch loses
    /// its closure row to the former parent and comes a step nearer to each bot above it, and its depth drops by one.
    /// Bots already removed inside the branch move with it, so the tree stays whole.
    /// </summary>
    public async Task MoveUp(Guid botId, Guid formerParentId, Guid? newParentId, CancellationToken cancellationToken)
    {
        var branch = db.BotAncestors.Where(row => row.AncestorBotId == botId).Select(row => row.DescendantBotId);
        var above = db.BotAncestors.Where(row => row.DescendantBotId == formerParentId && row.Distance > 0).Select(row => row.AncestorBotId);

        await db.BotAncestors
            .Where(row => row.AncestorBotId == formerParentId && branch.Contains(row.DescendantBotId))
            .ExecuteDeleteAsync(cancellationToken);
        await db.BotAncestors
            .Where(row => branch.Contains(row.DescendantBotId) && above.Contains(row.AncestorBotId))
            .ExecuteUpdateAsync(set => set.SetProperty(row => row.Distance, row => row.Distance - 1), cancellationToken);
        await db.Bots
            .Where(bot => branch.Contains(bot.Id))
            .ExecuteUpdateAsync(set => set.SetProperty(bot => bot.Depth, bot => bot.Depth - 1), cancellationToken);
        await db.Bots
            .Where(bot => bot.Id == botId)
            .ExecuteUpdateAsync(set => set.SetProperty(bot => bot.ParentBotId, newParentId), cancellationToken);
    }

    /// <summary>
    /// Moves a bot and everything beneath it to beneath <paramref name="newParent"/>, or to the top when that is null.
    /// Every bot of the branch loses its closure rows to the bots that were above the moved bot and gains one to each bot
    /// above the new parent, each a step further than that bot is from the parent, and its depth shifts by the same
    /// amount as the moved bot's. Bots already removed inside the branch move with it, so the tree stays whole. The
    /// moved bot is changed on the tracked entity and saved with the rest of the scope.
    /// </summary>
    public async Task MoveBranch(Bot bot, Bot? newParent, CancellationToken cancellationToken)
    {
        var branch = await db.BotAncestors.AsNoTracking()
            .Where(row => row.AncestorBotId == bot.Id)
            .ToListAsync(cancellationToken);
        var ids = branch.Select(row => row.DescendantBotId).ToList();
        var above = newParent is null
            ? []
            : await db.BotAncestors.AsNoTracking().Where(row => row.DescendantBotId == newParent.Id).ToListAsync(cancellationToken);
        var shift = (newParent is null ? 0 : newParent.Depth + 1) - bot.Depth;

        await db.BotAncestors
            .Where(row => ids.Contains(row.DescendantBotId) && !ids.Contains(row.AncestorBotId))
            .ExecuteDeleteAsync(cancellationToken);

        foreach (var up in above)
        {
            foreach (var down in branch)
            {
                db.BotAncestors.Add(new BotAncestor
                {
                    AncestorBotId = up.AncestorBotId,
                    DescendantBotId = down.DescendantBotId,
                    Distance = up.Distance + 1 + down.Distance,
                });
            }
        }

        await db.Bots
            .Where(other => ids.Contains(other.Id) && other.Id != bot.Id)
            .ExecuteUpdateAsync(set => set.SetProperty(other => other.Depth, other => other.Depth + shift), cancellationToken);
        bot.ParentBotId = newParent?.Id;
        bot.Depth += shift;
    }

    /// <summary>How many bots directly beneath this one have not been removed.</summary>
    public Task<int> CountChildren(Guid parentId, CancellationToken cancellationToken) =>
        db.Bots.CountAsync(bot => bot.ParentBotId == parentId && bot.Status != BotStatus.Removed, cancellationToken);

    /// <summary>The bot and every bot above it, read through the closure table.</summary>
    public Task<List<Bot>> ListSelfAndAncestors(Guid botId, CancellationToken cancellationToken) =>
        db.Bots.AsNoTracking()
            .Where(bot => db.BotAncestors.Any(row => row.DescendantBotId == botId && row.AncestorBotId == bot.Id))
            .OrderBy(bot => bot.Depth)
            .ToListAsync(cancellationToken);

    /// <summary>Every bot beneath this one, at any depth, that has not been removed: nearest first, then by name.</summary>
    public Task<List<Bot>> ListDescendants(Guid botId, CancellationToken cancellationToken) =>
        db.Bots.AsNoTracking()
            .Where(bot => bot.Status != BotStatus.Removed)
            .Where(bot => db.BotAncestors.Any(row => row.AncestorBotId == botId && row.DescendantBotId == bot.Id && row.Distance > 0))
            .OrderBy(bot => bot.Depth)
            .ThenBy(bot => bot.Name)
            .ThenBy(bot => bot.Id)
            .ToListAsync(cancellationToken);

    /// <summary>Whether one bot is beneath another, at any depth. A bot is never beneath itself.</summary>
    public Task<bool> IsBeneath(Guid botId, Guid ancestorBotId, CancellationToken cancellationToken) =>
        db.BotAncestors.AnyAsync(
            row => row.DescendantBotId == botId && row.AncestorBotId == ancestorBotId && row.Distance > 0,
            cancellationToken);

    /// <summary>Adds a bot at the top of the tree, with its own closure row. Without that row a bot gets no grants at all.</summary>
    public void AddRootBot(Bot bot)
    {
        db.Bots.Add(bot);
        db.BotAncestors.Add(new BotAncestor { AncestorBotId = bot.Id, DescendantBotId = bot.Id, Distance = 0 });
    }

    /// <summary>
    /// Adds a bot beneath its <see cref="Bot.ParentBotId"/>, with its own closure row and one to every bot above it,
    /// each a step further than that bot is from the parent.
    /// </summary>
    public async Task AddChildBot(Bot bot, CancellationToken cancellationToken)
    {
        var above = await db.BotAncestors.AsNoTracking()
            .Where(row => row.DescendantBotId == bot.ParentBotId)
            .ToListAsync(cancellationToken);

        db.Bots.Add(bot);
        db.BotAncestors.Add(new BotAncestor { AncestorBotId = bot.Id, DescendantBotId = bot.Id, Distance = 0 });

        foreach (var row in above)
        {
            db.BotAncestors.Add(new BotAncestor { AncestorBotId = row.AncestorBotId, DescendantBotId = bot.Id, Distance = row.Distance + 1 });
        }
    }

    #endregion
}
