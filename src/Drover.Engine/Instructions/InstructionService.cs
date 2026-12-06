namespace Drover.Engine.Instructions;

/// <summary>The outcome of saving a space's instructions: what is stored now, or why the save was refused. Neither when the space is gone.</summary>
public sealed record SpaceInstructionsChange(SpaceInstructionsResponse? Instructions, string? Problem = null);

/// <summary>
/// Instructions written once and added to every bot: a space's named blocks and default style, which every member
/// reads and owners and admins change, and each person's own output style, which only they read and change. All of
/// it is instructions to the model: nothing here grants a tool or changes a rule or a limit. A change to a space's
/// instructions is recorded in the audit log by name, length and hash, never by its text.
/// </summary>
public sealed class InstructionService(
    InstructionRepository instructions,
    AccountRepository accounts,
    TenantScope scope,
    TenantContext tenant,
    AuditLog audit,
    TimeProvider time,
    ILogger<InstructionService> logger)
{
    #region Private Fields

    public const string ChangedAction = "space.instructions_changed";

    #endregion

    #region Public Methods

    /// <summary>The space's blocks in order and its default style. Runs in the caller's tenant scope.</summary>
    public async Task<SpaceInstructionsResponse?> GetSpaceInstructions(Guid spaceId, CancellationToken cancellationToken)
    {
        if (await accounts.GetSpace(spaceId, cancellationToken) is not { } space)
        {
            return null;
        }

        var blocks = await instructions.ListSpaceInstructions(cancellationToken);
        return ToResponse(blocks, space.Settings.DefaultOutputStyle);
    }

    /// <summary>
    /// Replaces the space's blocks with <paramref name="request"/>'s, in its order, and its default style when one is
    /// given. A stored block left out is removed. Runs in the caller's tenant scope; the caller is an owner or admin.
    /// </summary>
    public async Task<SpaceInstructionsChange> SetSpaceInstructions(
        Guid spaceId,
        SetSpaceInstructionsRequest request,
        AuditActor actor,
        CancellationToken cancellationToken)
    {
        if (FindProblem(request) is { } problem)
        {
            return new(null, problem);
        }

        if (await accounts.GetSpaceForUpdate(spaceId, cancellationToken) is not { } space)
        {
            return new(null);
        }

        var stored = await instructions.GetSpaceInstructionsForUpdate(cancellationToken);
        var requested = request.Blocks;

        if (requested is not null && requested.Any(block => block.Id is { } id && stored.All(found => found.Id != id)))
        {
            return new(null, "Someone else changed these instructions while you were editing. Reload them and try again.");
        }

        var before = Snapshot(stored, space.Settings.DefaultOutputStyle);
        var kept = requested is null ? stored : Apply(stored, requested);

        if (request.DefaultStyle is { } style)
        {
            space.Settings = space.Settings with { DefaultOutputStyle = style.Trim() };
        }

        if (audit.Record(actor, ChangedAction, AuditTargets.Space, space.Id, before, Snapshot(kept, space.Settings.DefaultOutputStyle)))
        {
            logger.LogInformation("Instructions of space {SpaceId} changed: {Blocks} blocks", space.Id, kept.Count);
        }

        return new(ToResponse(kept, space.Settings.DefaultOutputStyle));
    }

    /// <summary>The person's own style, in any space. Empty when they have none. Opens its own user scope.</summary>
    public async Task<OutputStyleSetting> GetOutputStyle(Guid userId, CancellationToken cancellationToken)
    {
        tenant.SetUser(userId);
        await using var work = await scope.Begin(cancellationToken);
        var kept = await instructions.FindOutputStyle(userId, cancellationToken);
        await work.Commit(cancellationToken);
        return new(kept?.Text ?? string.Empty);
    }

    /// <summary>
    /// Saves the person's own style, or clears it when the text is blank. Returns why it was refused, or null. Opens
    /// its own user scope.
    /// </summary>
    public async Task<string?> SetOutputStyle(Guid userId, string? text, CancellationToken cancellationToken)
    {
        var style = text?.Trim() ?? string.Empty;

        if (style.Length > FieldLimits.OutputStyle)
        {
            return StyleTooLong("your style");
        }

        tenant.SetUser(userId);
        await using var work = await scope.Begin(cancellationToken);
        await instructions.SaveOutputStyle(userId, style, time.GetUtcNow(), cancellationToken);
        await work.Commit(cancellationToken);
        return null;
    }

    /// <summary>Why the request cannot be saved, naming the limit it is over, or null.</summary>
    public static string? FindProblem(SetSpaceInstructionsRequest request)
    {
        if (request.DefaultStyle is { } style && style.Trim().Length > FieldLimits.OutputStyle)
        {
            return StyleTooLong("the space's default style");
        }

        if (request.Blocks is not { } blocks)
        {
            return null;
        }

        if (blocks.Count > FieldLimits.InstructionBlocks)
        {
            return $"A space can have up to {FieldLimits.InstructionBlocks} blocks of instructions.";
        }

        foreach (var block in blocks)
        {
            if (string.IsNullOrWhiteSpace(block.Name) || block.Name.Trim().Length > FieldLimits.InstructionBlockName)
            {
                return $"Give every block a name of up to {FieldLimits.InstructionBlockName} characters.";
            }

            if ((block.Text ?? string.Empty).Trim().Length > FieldLimits.InstructionBlock)
            {
                return $"Keep each block under {FieldLimits.InstructionBlock} characters. \"{block.Name.Trim()}\" is longer.";
            }
        }

        if (blocks.Select(block => block.Id).OfType<Guid>().GroupBy(id => id).Any(group => group.Count() > 1))
        {
            return "Each block can appear only once.";
        }

        if (blocks.GroupBy(block => block.Name.Trim(), StringComparer.OrdinalIgnoreCase).Any(group => group.Count() > 1))
        {
            return "Give each block its own name, so a run's activity can say which ones it was given.";
        }

        return blocks.Sum(block => (block.Text ?? string.Empty).Trim().Length) > FieldLimits.SpaceInstructions
            ? $"Keep all the blocks together under {FieldLimits.SpaceInstructions} characters."
            : null;
    }

    #endregion

    #region Private Methods

    private List<SpaceInstruction> Apply(List<SpaceInstruction> stored, IReadOnlyList<SpaceInstructionBlock> requested)
    {
        var now = time.GetUtcNow();
        List<SpaceInstruction> kept = [];

        foreach (var (block, position) in requested.Select((block, position) => (block, position)))
        {
            var name = block.Name.Trim();
            var text = (block.Text ?? string.Empty).Trim();

            if (stored.FirstOrDefault(found => found.Id == block.Id) is { } existing)
            {
                if (existing.Name != name || existing.Text != text || existing.Enabled != block.Enabled || existing.Position != position)
                {
                    (existing.Name, existing.Text, existing.Enabled, existing.Position, existing.UpdatedAt) =
                        (name, text, block.Enabled, position, now);
                }

                kept.Add(existing);
                continue;
            }

            var added = new SpaceInstruction
            {
                Name = name,
                Text = text,
                Enabled = block.Enabled,
                Position = position,
                CreatedAt = now,
                UpdatedAt = now,
            };
            instructions.Add(added);
            kept.Add(added);
        }

        foreach (var removed in stored.Where(found => kept.All(block => block.Id != found.Id)))
        {
            instructions.Remove(removed);
        }

        return kept;
    }

    private static SpaceInstructionsResponse ToResponse(IEnumerable<SpaceInstruction> blocks, string defaultStyle) =>
        new([.. blocks.Select(block => new SpaceInstructionBlock(block.Id, block.Name, block.Text, block.Enabled))], defaultStyle);

    private static string StyleTooLong(string whose) =>
        $"Keep {whose} under {FieldLimits.OutputStyle} characters.";

    // Never write instruction or style text into the append-only audit log: record names, lengths and hashes instead.
    private static JsonObject Snapshot(IEnumerable<SpaceInstruction> blocks, string defaultStyle) =>
        AuditLog.Snapshot(new
        {
            Blocks = blocks.Select(block => new
            {
                block.Id,
                block.Name,
                block.Enabled,
                TextLength = block.Text.Length,
                TextSha256 = Sha256Hex(block.Text),
            }),
            DefaultStyleLength = defaultStyle.Length,
            DefaultStyleSha256 = Sha256Hex(defaultStyle),
        });

    private static string Sha256Hex(string text)
    {
        Span<byte> digest = stackalloc byte[SHA256.HashSizeInBytes];
        SHA256.HashData(Encoding.UTF8.GetBytes(text), digest);
        return Convert.ToHexStringLower(digest);
    }

    #endregion
}
