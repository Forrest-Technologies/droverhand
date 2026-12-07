namespace Drover.Data.Repositories;

/// <summary>
/// The instructions written once for every bot: the current space's blocks and the current person's output style.
/// Space isolation shows a caller only their space's blocks, and user isolation only their own style. Runs inside the
/// caller's tenant scope.
/// </summary>
public sealed class InstructionRepository(DroverDbContext db)
{
    #region Public Methods

    /// <summary>Every block of the space, in the order bots read them, enabled or not.</summary>
    public Task<List<SpaceInstruction>> ListSpaceInstructions(CancellationToken cancellationToken) =>
        db.SpaceInstructions.AsNoTracking()
            .OrderBy(block => block.Position)
            .ThenBy(block => block.Id)
            .ToListAsync(cancellationToken);

    /// <summary>The enabled blocks of the space, in the order bots read them.</summary>
    public Task<List<SpaceInstruction>> ListEnabledSpaceInstructions(CancellationToken cancellationToken) =>
        db.SpaceInstructions.AsNoTracking()
            .Where(block => block.Enabled)
            .OrderBy(block => block.Position)
            .ThenBy(block => block.Id)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// The tracked blocks of the space, locked until the transaction ends, so two people saving the set wait their
    /// turn instead of interleaving positions.
    /// </summary>
    public Task<List<SpaceInstruction>> GetSpaceInstructionsForUpdate(CancellationToken cancellationToken) =>
        db.SpaceInstructions.FromSql($"SELECT * FROM space_instructions FOR UPDATE")
            .OrderBy(block => block.Position)
            .ThenBy(block => block.Id)
            .ToListAsync(cancellationToken);

    public void Add(SpaceInstruction block) => db.SpaceInstructions.Add(block);

    public void Remove(SpaceInstruction block) => db.SpaceInstructions.Remove(block);

    public Task<UserOutputStyle?> FindOutputStyle(Guid userId, CancellationToken cancellationToken) =>
        db.UserOutputStyles.AsNoTracking().SingleOrDefaultAsync(style => style.UserId == userId, cancellationToken);

    /// <summary>Stores the person's style, or removes it when <paramref name="text"/> is empty.</summary>
    public async Task SaveOutputStyle(Guid userId, string text, DateTimeOffset at, CancellationToken cancellationToken)
    {
        var lockKey = $"user-output-style:{userId}";
        await db.Database.ExecuteSqlAsync(
            $"SELECT pg_advisory_xact_lock(hashtextextended({lockKey}, 0))",
            cancellationToken);

        var existing = await db.UserOutputStyles.SingleOrDefaultAsync(style => style.UserId == userId, cancellationToken);

        if (text.Length == 0)
        {
            if (existing is not null)
            {
                db.UserOutputStyles.Remove(existing);
            }

            return;
        }

        if (existing is null)
        {
            db.UserOutputStyles.Add(new UserOutputStyle { UserId = userId, Text = text, UpdatedAt = at });
            return;
        }

        existing.Text = text;
        existing.UpdatedAt = at;
    }

    #endregion
}
