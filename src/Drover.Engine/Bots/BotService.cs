namespace Drover.Engine.Bots;

/// <summary>
/// Bots of the current space: reading them, and every change a person makes to one. Each change is checked here, on
/// the server, and written to the audit log in the same scope. The caller, an endpoint, owns the tenant scope.
/// </summary>
public sealed class BotService(
    BotRepository bots,
    FileRepository files,
    ModelConnectionRepository connections,
    ToolRepository tools,
    ToolConnectionRepository toolConnections,
    BotRuleRepository rules,
    ToolCatalog catalog,
    AccountRepository accounts,
    TenantContext tenant,
    AuditLog audit,
    PolicyService policies,
    SandboxRepository sandboxes,
    SandboxAvailability sandboxProvider,
    ModelFallbackService fallbacks,
    TimeProvider time,
    ILogger<BotService> logger)
{
    #region Private Fields

    public const int MaxNameLength = FieldLimits.BotName;

    public const int MaxDescriptionLength = FieldLimits.BotDescription;

    public const int MaxInstructionsLength = 32_000;

    public const int MaxModelLength = FieldLimits.ModelName;

    private const int MaxSymbolLength = 16;

    private const int MaxAllowedHosts = 50;

    private const int MaxBuildLimit = 1_000;

    private const double MaxTemperature = 2;

    private const int MaxEffortLength = 32;

    private const int MaxAnswerTokens = 1_000_000;

    private const int MaxKeptMessages = 10_000;

    private const int MaxVoiceLength = 200;

    #endregion

    #region Public Methods

    // Take the space row, then the tree lock, then bots and any sandbox rows.
    // Set and Apply hold the first two locks when they call Update in the same transaction.
    internal async Task<Space?> LockSpaceAndTree(CancellationToken cancellationToken)
    {
        var space = tenant.SpaceId is { } spaceId
            ? await accounts.GetSpaceForUpdate(spaceId, cancellationToken)
            : null;

        await bots.LockTree(cancellationToken);
        return space;
    }

    public Task<List<Bot>> ListBots(CancellationToken cancellationToken) => bots.ListBots(cancellationToken);

    public async Task<Bot?> FindBot(Guid id, CancellationToken cancellationToken) =>
        await bots.FindBot(id, cancellationToken) is { Status: not BotStatus.Removed } bot ? bot : null;

    /// <summary>The bot with everything its editor shows, or null when there is no such bot.</summary>
    public async Task<BotView?> FindBotView(Guid id, CancellationToken cancellationToken) =>
        await FindBot(id, cancellationToken) is { } bot
            ? new BotView(bot, await bots.ListSandboxShares(id, cancellationToken))
            : null;

    /// <summary>
    /// Creates a bot, at the top of the tree or beneath a parent of this space, and gives it the tools every new bot
    /// starts with. A bot beneath a parent gets each of those tools only as far as the parent holds it now. The maker
    /// is a person, or a bot acting for one; the new bot records both.
    /// </summary>
    public async Task<BotChange> Create(NewBot request, AuditActor maker, CancellationToken cancellationToken)
    {
        var space = (await LockSpaceAndTree(cancellationToken))?.Settings ?? new();
        var botId = (Guid?)null;

        if (request.RequestId is { } requestId)
        {
            if (requestId == Guid.Empty)
            {
                return new BotChange(null, "Choose a request id that is not empty.");
            }

            if (tenant.SpaceId is not { } spaceId)
            {
                return new BotChange(null, "Choose a space for the bot.");
            }

            botId = BotRequestIds.For(spaceId, maker, requestId);

            if (await FindReplay(botId.Value, cancellationToken) is { } replay)
            {
                return replay;
            }
        }

        var (name, description, instructions) = (request.Name, request.DescriptionForBots, request.Instructions);

        if (string.IsNullOrWhiteSpace(name) || name.Trim().Length > MaxNameLength)
        {
            return new BotChange(null, $"Give the bot a name of up to {MaxNameLength} characters.");
        }

        if (description.Length > MaxDescriptionLength)
        {
            return new BotChange(null, $"Keep what this bot is for under {MaxDescriptionLength} characters.");
        }

        if (instructions.Length > MaxInstructionsLength)
        {
            return new BotChange(null, $"Keep the instructions under {MaxInstructionsLength} characters.");
        }

        var defaults = space.BotDefaults;
        var makerBot = maker.BotId is { } makerId ? await bots.FindBot(makerId, cancellationToken) : null;
        var connectionId = request.ModelConnectionId;
        var requestedModel = request.Model;

        if (connectionId == Guid.Empty)
        {
            (connectionId, requestedModel) = await FindStartingModel(defaults, makerBot, cancellationToken);
        }

        var connection = await connections.FindConnection(connectionId, cancellationToken);

        if (connection is null)
        {
            return new BotChange(null, "Choose a model connection of this space.");
        }

        var chosen = string.IsNullOrWhiteSpace(requestedModel) ? connection.DefaultModel : requestedModel.Trim();

        if (string.IsNullOrWhiteSpace(chosen) || chosen.Length > MaxModelLength)
        {
            return new BotChange(null, "Choose a model for the bot.");
        }

        var sandboxPolicy = request.SandboxPolicy ?? defaults.SandboxPolicy;
        var sandboxSettings = request.SandboxSettings ?? defaults.StartingSandbox();

        if (makerBot is not null)
        {
            if (FindMakerSandboxProblem(makerBot, request.SandboxPolicy, request.SandboxSettings,
                "This bot cannot make a bot with") is { } makerProblem)
            {
                return new BotChange(null, makerProblem);
            }

            sandboxPolicy = BotDefaults.Stricter(sandboxPolicy, makerBot.SandboxPolicy);
            sandboxSettings = sandboxPolicy is SandboxPolicy.None
                ? new()
                : sandboxSettings with
                {
                    Network = BotDefaults.Stricter(sandboxSettings.Network, makerBot.SandboxSettings.Network),
                    Desktop = sandboxSettings.Desktop && makerBot.SandboxSettings.Desktop,
                    AllowedHosts = [],
                };
        }

        if (request.SandboxPolicy is null && request.SandboxSettings is null)
        {
            // A default the deployment has since stopped allowing is not used: the bot starts with no sandbox, the
            // strictest choice, rather than failing to be made.
            if (await FindSandboxSettingsProblem(botId ?? Guid.Empty, sandboxPolicy, sandboxSettings, [], cancellationToken) is not null)
            {
                (sandboxPolicy, sandboxSettings) = (SandboxPolicy.None, new());
            }
        }
        else
        {
            if (await FindSandboxSettingsProblem(botId ?? Guid.Empty, sandboxPolicy, sandboxSettings, [], cancellationToken) is { } sandboxProblem)
            {
                return new BotChange(null, sandboxProblem);
            }

            if (defaults.FindLooserSandbox(sandboxPolicy, sandboxSettings) is { } looser)
            {
                return new BotChange(null, looser);
            }

            if (await FindScreenReaderProblem(sandboxSettings.ScreenReader, cancellationToken) is { } readerProblem)
            {
                return new BotChange(null, readerProblem);
            }
        }

        if (await FindCountProblem(space, cancellationToken) is { } full)
        {
            return new BotChange(null, full);
        }

        Bot? parent = null;

        if (request.ParentBotId is { } parentId)
        {
            parent = await bots.LockBot(parentId, cancellationToken);

            if (parent is null)
            {
                return new BotChange(null, "Choose a parent bot of this space.");
            }

            if (await FindTreeProblem(parent, 0, space, cancellationToken) is { } problem)
            {
                return new BotChange(null, problem);
            }
        }

        var bot = new Bot
        {
            Id = botId ?? Guid.CreateVersion7(),
            Name = name.Trim(),
            Handle = await FindFreeHandle(name, null, cancellationToken),
            DescriptionForBots = description,
            Instructions = instructions,
            ModelConnectionId = connection.Id,
            Model = chosen,
            MemorySettings = new() { Enabled = defaults.MemoryEnabled && makerBot?.MemorySettings.Enabled != false },
            Voice = await StartingVoice(defaults.Voice, cancellationToken),
            RunLimits = StartingLimits(defaults, makerBot?.RunLimits, policies.Runs(space)),
            SandboxPolicy = sandboxPolicy,
            SandboxSettings = sandboxSettings with
            {
                AllowedHosts = [.. sandboxSettings.AllowedHosts.Select(host => host.Trim().ToLowerInvariant())],
                ScreenReader = sandboxSettings.ScreenReader is { } reader ? reader with { Model = reader.Model.Trim() } : null,
            },
            ParentBotId = parent?.Id,
            Depth = parent is null ? 0 : parent.Depth + 1,
            Status = request.Paused ? BotStatus.Paused : BotStatus.Active,
            CreatedByUserId = maker.UserId,
            CreatedByBotId = maker.BotId,
        };
        var granted = await AddToTree(bot, parent, maker, request.AdditionalGrants, cancellationToken);
        var about = parent is null ? null : new JsonObject { ["parent_bot_id"] = parent.Id };
        audit.Record(maker, "bot.created", AuditTargets.Bot, bot.Id, null, Snapshot(bot, [], granted), about);

        logger.LogInformation("Bot {BotId} created", bot.Id);
        return new BotChange(bot, null)
        {
            GrantedTools = [.. granted.Select(entry => entry.Tool).Distinct(StringComparer.Ordinal).OrderBy(tool => tool, StringComparer.Ordinal)],
        };
    }

    // A request with a retry identity makes a bot whose id is worked out from the space, the maker and that identity, so
    // the bot a lost answer left behind is the one a repeat of the request finds, and nothing else is: a bot is never
    // found by what it is called or says, so another person's bot of the same name is never taken for this one. The id
    // is never one the client picked, so it cannot meet a bot of another space: the same identity sent from two spaces
    // makes two bots, and what a caller sees does not depend on any other space. Create holds the tree lock, so a
    // repeat that overlaps the request it repeats waits for it to commit and then finds its bot. A bot that was removed
    // is not brought back by a repeat.
    private async Task<BotChange?> FindReplay(Guid id, CancellationToken cancellationToken)
    {
        if (await bots.FindBot(id, cancellationToken) is not { } held)
        {
            return null;
        }

        return held.Status is not BotStatus.Removed
            ? new BotChange(held, null)
            : new BotChange(null, "That request was already used for a bot that was removed. Start the bot again.");
    }

    /// <summary>Replaces a bot's definition with the edit, when every part of the edit holds.</summary>
    public Task<BotChange> Update(Guid id, BotEdit edit, AuditActor actor, CancellationToken cancellationToken) =>
        Update(id, edit, actor, keepRetiredSheet: false, cancellationToken);

    public async Task<BotChange> Update(
        Guid id, BotEdit edit, AuditActor actor, bool keepRetiredSheet, CancellationToken cancellationToken)
    {
        var space = (await LockSpaceAndTree(cancellationToken))?.Settings ?? new();

        if (await bots.GetBotForUpdate(id, cancellationToken) is not { } bot)
        {
            return BotChange.NotFound;
        }

        // A handle the old name made follows the new name. The client says so when the handle it sends is the new
        // name's, not one a person chose, and it may be taken by another bot: the server then adds a number as it does
        // for a new bot. A handle a person chose is used as it came, and a taken one is refused.
        // What is stored decides before the spelling does: a handle a person set is never the name's, whatever it is
        // spelled like.
        if (edit.HandleFollowsName is true
            && !bot.HandleChosen
            && edit.Handle != bot.Handle
            && edit.Name.Trim() != bot.Name
            && BotHandles.Follows(bot.Handle, bot.Name)
            && edit.Handle == BotHandles.Stem(edit.Name)
            && await bots.HandleExists(edit.Handle, bot.Id, cancellationToken))
        {
            edit = edit with { Handle = await FindFreeHandle(edit.Name, bot.Id, cancellationToken) };
        }

        if (keepRetiredSheet)
        {
            edit = edit with { Avatar = edit.Avatar with { Sheet = bot.Avatar.Sheet, SheetFileId = bot.Avatar.SheetFileId } };
        }

        var simliFaceId = bot.Avatar.SimliFaceId;
        var talkingAvatarId = bot.Avatar.TalkingAvatarId;
        if (edit.SimliFaceId is { } supplied)
        {
            var face = supplied.Trim();
            if (face.Length == 0)
            {
                simliFaceId = null;
            }
            else if (Guid.TryParseExact(face, "D", out var idFromSimli) && idFromSimli != Guid.Empty)
            {
                simliFaceId = idFromSimli;
                talkingAvatarId = null;
            }
            else
            {
                return new BotChange(null, "Paste the face ID from Simli, or leave it empty.");
            }
        }

        if (edit.TalkingAvatarId is { } suppliedAvatar)
        {
            var avatarId = suppliedAvatar.Trim();
            if (!TalkingAvatarSelection.IsValid(avatarId))
            {
                return new BotChange(null, TalkingAvatarSelection.InvalidId);
            }

            talkingAvatarId = avatarId.Length == 0 ? null : avatarId;
            if (talkingAvatarId is not null)
            {
                simliFaceId = null;
            }
        }

        edit = edit with { Avatar = edit.Avatar with { SimliFaceId = simliFaceId, TalkingAvatarId = talkingAvatarId } };
        if (await FindProblem(bot, edit, actor, space, keepRetiredSheet, cancellationToken) is { } problem)
        {
            return new BotChange(null, problem);
        }

        var (approvalLevel, approvalProblem) = await ReadApprovalLevel(bot, edit.ApprovalLevel, cancellationToken);
        if (approvalProblem is not null)
        {
            return new BotChange(null, approvalProblem);
        }

        var formerPolicy = bot.SandboxPolicy;
        var before = Snapshot(bot, await bots.ListSandboxShares(id, cancellationToken));
        var sharedWith = edit.SandboxPolicy is SandboxPolicy.Named ? edit.SandboxSharedWith.Distinct().Order().ToList() : [];

        // A screen is part of the machine a sandbox is made from, so a change to it takes the bot's sandbox out of use.
        // Its next use makes one of the new kind and destroys this one; its files go with it, as the editor says.
        if (bot.SandboxSettings.Desktop != edit.SandboxSettings!.Desktop
            && await sandboxes.RetireLiveForOwner(bot.Id, time.GetUtcNow(), cancellationToken))
        {
            logger.LogInformation("Bot {BotId} changed its sandbox's screen; its sandbox is retired", bot.Id);
        }

        var retired = formerPolicy != edit.SandboxPolicy
            ? await RetireForPolicy(bot.Id, formerPolicy, edit.SandboxPolicy!.Value, cancellationToken)
            : [];

        bot.Name = edit.Name.Trim();
        // A choice is recorded and never undone by an update: a client that says the handle is the name's cannot take
        // a handle a person set back to following the name.
        bot.HandleChosen = edit.HandleFollowsName switch
        {
            true => bot.HandleChosen,
            false => true,
            null => bot.HandleChosen || edit.Handle != bot.Handle,
        };
        bot.Handle = edit.Handle;
        var formerAvatarFileId = bot.Avatar.FileId;
        var formerSheetFileId = bot.Avatar.SheetFileId;
        bot.Avatar = edit.Avatar;
        if (formerAvatarFileId is { } replaced
            && replaced != bot.Avatar.FileId
            && !await bots.AvatarUsedByAnotherBot(bot.Id, replaced, cancellationToken)
            && !await bots.AvatarSheetUsesFile(replaced, cancellationToken)
            && await files.FindFile(replaced, cancellationToken) is { BotId: not null } old)
        {
            files.Remove(old);
            await files.ReleaseBytes(old.SpaceId, old.Size, cancellationToken);
        }

        if (formerSheetFileId is { } replacedSheet
            && replacedSheet != bot.Avatar.SheetFileId
            && !await bots.AvatarSheetUsedByAnotherBot(bot.Id, replacedSheet, cancellationToken)
            && !await bots.AvatarUsesFile(replacedSheet, cancellationToken)
            && await files.FindFile(replacedSheet, cancellationToken) is { BotId: not null } oldSheet)
        {
            files.Remove(oldSheet);
            await files.ReleaseBytes(oldSheet.SpaceId, oldSheet.Size, cancellationToken);
        }
        bot.DescriptionForBots = edit.DescriptionForBots;
        bot.AcceptsBotRequests = edit.AcceptsBotRequests ?? bot.AcceptsBotRequests;
        bot.SuggestRules = edit.SuggestRules ?? bot.SuggestRules;
        bot.InitiativeAllowed = edit.InitiativeAllowed ?? bot.InitiativeAllowed;
        bot.IgnoresSpaceInstructions = edit.IgnoresSpaceInstructions ?? bot.IgnoresSpaceInstructions;
        bot.ApprovalLevel = approvalLevel;
        bot.Instructions = edit.Instructions;
        bot.ModelConnectionId = edit.ModelConnectionId;
        bot.Model = edit.Model.Trim();
        bot.ModelSettings = edit.ModelSettings! with
        {
            Fallbacks = [.. edit.ModelSettings.Fallbacks.Select(fallback => fallback with { Model = fallback.Model.Trim() })],
        };
        bot.MemorySettings = edit.MemorySettings!;
        bot.SandboxPolicy = edit.SandboxPolicy!.Value;
        bot.SandboxSettings = edit.SandboxSettings! with
        {
            AllowedHosts = [.. edit.SandboxSettings.AllowedHosts.Select(host => host.Trim().ToLowerInvariant())],
            ScreenReader = edit.SandboxSettings.ScreenReader is { } reader ? reader with { Model = reader.Model.Trim() } : null,
        };
        bot.Voice = edit.Voice;
        bot.BuildLimits = edit.BuildLimits;
        bot.RunLimits = edit.RunLimits;
        await bots.ReplaceSandboxShares(id, sharedWith, cancellationToken);

        if (audit.Record(actor, "bot.updated", AuditTargets.Bot, bot.Id, before, Snapshot(bot, sharedWith), Retired(retired)))
        {
            logger.LogInformation("Bot {BotId} updated", bot.Id);
        }

        return new BotChange(bot, null) { SandboxSharedWith = sharedWith };
    }

    /// <summary>
    /// Makes a second bot from this one's definition. The copy has no parent, a name and handle of its own, and the
    /// tools this bot can use right now. Schedules are not copied: two bots answering one schedule is never wanted.
    /// </summary>
    public async Task<BotChange> Duplicate(Guid id, Guid actorUserId, CancellationToken cancellationToken)
    {
        var space = (await LockSpaceAndTree(cancellationToken))?.Settings ?? new();

        if (await FindBot(id, cancellationToken) is not { } source)
        {
            return BotChange.NotFound;
        }

        if (await FindCountProblem(space, cancellationToken) is { } full)
        {
            return new BotChange(null, full);
        }

        // A copy is a new bot, so it is held to the space's defaults as a new bot is.
        var defaults = space.BotDefaults;
        if ((defaults.FindLooserMemory(source.MemorySettings.Enabled) ?? defaults.FindLooserSandbox(source.SandboxPolicy, source.SandboxSettings)) is { } looser)
        {
            return new BotChange(null, looser);
        }

        var name = CopyName(source.Name);
        var copy = new Bot
        {
            Name = name,
            Handle = await FindFreeHandle(name, null, cancellationToken),
            Avatar = source.Avatar with { SimliFaceId = null, TalkingAvatarId = null },
            DescriptionForBots = source.DescriptionForBots,
            Instructions = source.Instructions,
            ModelConnectionId = source.ModelConnectionId,
            Model = source.Model,
            ModelSettings = source.ModelSettings,
            MemorySettings = source.MemorySettings,
            SandboxPolicy = source.SandboxPolicy,
            SandboxSettings = source.SandboxSettings,
            Voice = source.Voice,
            BuildLimits = source.BuildLimits,
            RunLimits = source.RunLimits,
            AcceptsBotRequests = source.AcceptsBotRequests,
            SuggestRules = source.SuggestRules,
            InitiativeAllowed = source.InitiativeAllowed,
            IgnoresSpaceInstructions = source.IgnoresSpaceInstructions,
            ApprovalLevel = source.ApprovalLevel,
            CreatedByUserId = actorUserId,
        };
        var sharedWith = await bots.ListSandboxShares(id, cancellationToken);
        bots.AddRootBot(copy);
        await bots.ReplaceSandboxShares(copy.Id, sharedWith, cancellationToken);

        var granted = await CopyGrants(source, copy, actorUserId, cancellationToken);
        var about = new JsonObject { ["copied_from"] = source.Id };
        audit.Record(actorUserId, "bot.duplicated", AuditTargets.Bot, copy.Id, null, Snapshot(copy, sharedWith, granted), about);

        logger.LogInformation("Bot {BotId} duplicated as {CopyId}", source.Id, copy.Id);
        return new BotChange(copy, null) { SandboxSharedWith = sharedWith };
    }

    /// <summary>Pauses a bot: it starts no run and uses no tool until it is resumed.</summary>
    public Task<BotChange> Pause(Guid id, AuditActor actor, CancellationToken cancellationToken) =>
        SetStatus(id, BotStatus.Paused, "bot.paused", actor, cancellationToken);

    public Task<BotChange> Resume(Guid id, AuditActor actor, CancellationToken cancellationToken) =>
        SetStatus(id, BotStatus.Active, "bot.resumed", actor, cancellationToken);

    /// <summary>
    /// Removes a bot. Its row, threads, and history stay; it is no longer listed and can do nothing. A bot with bots
    /// beneath it needs a choice for them, and is refused in words without one, so no caller can skip the question:
    /// <see cref="BotsBeneath.Remove"/> removes the whole branch, each bot as this one; <see cref="BotsBeneath.Keep"/>
    /// moves the bots directly beneath it, with everything beneath them, up beneath its parent, or to the top. Either
    /// happens whole or not at all, in the caller's scope.
    /// </summary>
    public async Task<BotChange> Remove(Guid id, BotsBeneath? beneath, AuditActor actor, CancellationToken cancellationToken)
    {
        await LockSpaceAndTree(cancellationToken);

        if (await bots.GetBotForUpdate(id, cancellationToken) is not { } bot)
        {
            return BotChange.NotFound;
        }

        var children = await bots.ListChildren(id, cancellationToken);

        if (children.Count > 0 && beneath is null)
        {
            return new BotChange(null, HasBotsBeneath(bot, children.Count));
        }

        var branch = beneath is BotsBeneath.Remove ? await bots.ListDescendantsForUpdate(id, cancellationToken) : [];

        if (beneath is BotsBeneath.Keep && children.Count > 0
            && await MoveUp(bot, children, actor, cancellationToken) is { } problem)
        {
            return new BotChange(null, problem);
        }

        await RemoveOne(bot, actor, null, cancellationToken);
        var with = new JsonObject { ["removed_with"] = bot.Id };

        foreach (var below in branch)
        {
            await RemoveOne(below, actor, with, cancellationToken);
        }

        return new BotChange(bot, null)
        {
            Beneath = beneath is BotsBeneath.Remove ? [.. branch.Select(below => below.Id)] : [.. children.Select(child => child.Id)],
        };
    }

    /// <summary>The sentence a remove is refused with when the bot has bots beneath it and no choice was made for them.</summary>
    public static string HasBotsBeneath(Bot bot, int children) =>
        $"{bot.Name} has {Count(children, "bot")} directly beneath it. Choose whether they are removed with it or kept and moved up.";

    /// <summary>
    /// Moves a bot, with everything beneath it, to beneath another bot of the space, or to the top when
    /// <paramref name="newParentId"/> is null. A bot cannot go beneath itself or a bot beneath it, and the new place
    /// must keep every cap the tree has: the space's depth and children caps and each new ancestor's own limits,
    /// counting the whole branch. The moved bot's own grants are lowered to what its former parent could do, so it
    /// never does more after the move than before, and it keeps a copy of every switched-on rule of a former ancestor
    /// that no longer applies to it. Each change is audited; a refusal changes nothing.
    /// </summary>
    public async Task<BotChange> Move(Guid id, Guid? newParentId, AuditActor actor, CancellationToken cancellationToken)
    {
        var space = (await LockSpaceAndTree(cancellationToken))?.Settings ?? new();

        if (await bots.GetBotForUpdate(id, cancellationToken) is not { } bot)
        {
            return BotChange.NotFound;
        }

        if (bot.ParentBotId == newParentId)
        {
            return new BotChange(bot, null) { SandboxSharedWith = await bots.ListSandboxShares(id, cancellationToken) };
        }

        Bot? parent = null;

        if (newParentId is { } parentId)
        {
            if (parentId == id || await bots.IsBeneath(parentId, id, cancellationToken))
            {
                return new BotChange(null, $"{bot.Name} cannot go beneath itself or a bot beneath it.");
            }

            parent = await bots.LockBot(parentId, cancellationToken);

            if (parent is null)
            {
                return new BotChange(null, "Choose a parent bot of this space.");
            }

            var branch = await bots.ListDescendants(id, cancellationToken);
            var levels = branch.Count == 0 ? 0 : branch.Max(below => below.Depth) - bot.Depth;

            if (await FindTreeProblem(parent, levels, space, cancellationToken) is { } problem)
            {
                return new BotChange(null, problem);
            }
        }

        await LowerToFormerParent(bot, actor, cancellationToken);
        await CopyFormerRules(bot, parent, actor, cancellationToken);
        var retired = await RetireForMove(bot, parent, cancellationToken);
        var former = bot.ParentBotId;
        await bots.MoveBranch(bot, parent, cancellationToken);
        audit.Record(
            actor,
            "bot.moved",
            AuditTargets.Bot,
            bot.Id,
            new JsonObject { ["parent_bot_id"] = former },
            new JsonObject { ["parent_bot_id"] = parent?.Id },
            Retired(retired));
        logger.LogInformation("Bot {BotId} moved from beneath {FormerBotId} to beneath {BotParentId}", bot.Id, former, parent?.Id);
        return new BotChange(bot, null) { SandboxSharedWith = await bots.ListSandboxShares(id, cancellationToken) };
    }

    #endregion

    #region Private Methods

    /// <summary>A new bot as the audit log keeps it: its definition and the tools it was given, by name.</summary>
    private static JsonObject Snapshot(Bot bot, IReadOnlyList<Guid> sharedWith, IReadOnlyList<(string Tool, ToolGrant Grant)> granted)
    {
        var snapshot = Snapshot(bot, sharedWith);
        snapshot["grants"] = new JsonArray([.. granted.OrderBy(entry => entry.Tool, StringComparer.Ordinal).Select(entry =>
        {
            var grant = GrantService.Snapshot(entry.Grant);
            grant["tool"] = entry.Tool;
            grant["tool_id"] = entry.Grant.ToolId;
            return (JsonNode)grant;
        })]);
        return snapshot;
    }

    private static JsonObject Snapshot(Bot bot, IReadOnlyList<Guid> sharedWith) =>
        AuditLog.Snapshot(new
        {
            bot.Name,
            bot.Handle,
            bot.Avatar,
            bot.DescriptionForBots,
            bot.Instructions,
            bot.ModelConnectionId,
            bot.Model,
            bot.ModelSettings,
            bot.MemorySettings,
            bot.SandboxPolicy,
            bot.SandboxSettings,
            SandboxSharedWith = sharedWith,
            bot.Voice,
            bot.BuildLimits,
            bot.RunLimits,
            bot.AcceptsBotRequests,
            bot.SuggestRules,
            bot.InitiativeAllowed,
            bot.IgnoresSpaceInstructions,
            ApprovalLevel = BotViews.ApprovalLevelWord(bot.ApprovalLevel),
            bot.Status,
        });

    /// <summary>
    /// The bot's approval level after an edit, or why the edit is refused. A word left out keeps what is stored, and
    /// a stored level is kept as it is even where the space has since locked a stricter one, so an unrelated change
    /// is never refused for it; the tool gate holds the bot to the space's level all the same. A new level may be
    /// looser than the space's only while the space has not locked its level, and never looser than the deployment.
    /// </summary>
    private async Task<(ApprovalLevel? Level, string? Problem)> ReadApprovalLevel(Bot bot, string? word, CancellationToken cancellationToken)
    {
        if (word is null || word == BotViews.ApprovalLevelWord(bot.ApprovalLevel))
        {
            return (bot.ApprovalLevel, null);
        }

        if (word == ApprovalLevels.FollowSpaceName)
        {
            return (null, null);
        }

        if (ApprovalLevels.Parse(word) is not { } chosen)
        {
            return (null, ApprovalLevelService.UnknownBotLevel);
        }

        var space = (await accounts.GetSpace(bot.SpaceId, cancellationToken))?.Settings ?? new SpaceSettings();
        if (chosen > policies.Deployment.LoosestApprovalLevel)
        {
            return (null, ApprovalLevelService.LooserThanServer(policies.Deployment.LoosestApprovalLevel));
        }

        if (space.ApprovalLevelLocked && chosen > space.ApprovalLevel)
        {
            return (null, ApprovalLevelService.LooserThanLockedSpace(space.ApprovalLevel));
        }

        var above = (await bots.ListAncestorApprovalLevels(bot.Id, cancellationToken))
            .Select(level => level ?? space.ApprovalLevel)
            .DefaultIfEmpty(chosen)
            .Min();
        return chosen > above ? (null, ApprovalLevelService.LooserThanBotAbove(above)) : (chosen, null);
    }

    /// <summary>
    /// Retires the sandboxes a change of a bot's policy takes from their owners. Only a subtree share above them
    /// decides for the bots beneath, so they are looked at only when the old or the new policy is subtree. The caller
    /// holds the tree lock, so no other change to the tree moves an owner while this works it out.
    /// </summary>
    private async Task<List<Guid>> RetireForPolicy(Guid botId, SandboxPolicy former, SandboxPolicy policy, CancellationToken cancellationToken)
    {
        var beneath = former is SandboxPolicy.Subtree || policy is SandboxPolicy.Subtree
            ? await bots.ListDescendants(botId, cancellationToken)
            : [];
        var candidates = beneath.ToDictionary(below => below.Id, below => below.SandboxPolicy);
        candidates[botId] = policy;

        // The stored path still has the policy before the edit; the edited bot's entry carries the new one.
        return await RetireNoLongerOwned(
            candidates,
            async id => [.. (await bots.ListSandboxPath(id, cancellationToken)).Select(entry => entry.BotId == botId ? entry with { Policy = policy } : entry)],
            cancellationToken);
    }

    /// <summary>
    /// Retires the sandboxes a move takes from their owners: a bot of the moved branch that comes beneath a subtree
    /// share no longer owns its own. Worked out before the move, from the branch's own path and the new parent's.
    /// </summary>
    private async Task<List<Guid>> RetireForMove(Bot bot, Bot? parent, CancellationToken cancellationToken)
    {
        var above = parent is null ? [] : await bots.ListSandboxPath(parent.Id, cancellationToken);
        var candidates = (await bots.ListDescendants(bot.Id, cancellationToken)).ToDictionary(below => below.Id, below => below.SandboxPolicy);
        candidates[bot.Id] = bot.SandboxPolicy;

        return await RetireNoLongerOwned(
            candidates,
            async id =>
            {
                var path = await bots.ListSandboxPath(id, cancellationToken);
                var toMoved = path.Single(entry => entry.BotId == bot.Id).Distance;
                return [.. path.Where(entry => entry.Distance <= toMoved), .. above.Select(entry => entry with { Distance = entry.Distance + toMoved + 1 })];
            },
            cancellationToken);
    }

    /// <summary>
    /// Retires the live sandbox of each candidate that will no longer own one, the way a removed bot's is: kept,
    /// paused, for the retention period, then destroyed by the sweep. Nothing here calls the provider. The bots whose
    /// sandbox was retired.
    /// </summary>
    private async Task<List<Guid>> RetireNoLongerOwned(
        Dictionary<Guid, SandboxPolicy> candidates,
        Func<Guid, Task<List<SandboxPathEntry>>> pathAfter,
        CancellationToken cancellationToken)
    {
        List<Guid> retired = [];

        foreach (var id in (await sandboxes.ListLiveOwners(candidates.Keys, cancellationToken)).Order())
        {
            if (!SandboxGroups.StillOwns(id, candidates[id], await pathAfter(id))
                && await sandboxes.RetireLiveForOwner(id, time.GetUtcNow() + policies.SandboxRetention(), cancellationToken))
            {
                logger.LogInformation("Bot {BotId} no longer owns its sandbox; it is retired", id);
                retired.Add(id);
            }
        }

        return retired;
    }

    /// <summary>What an audit row adds when a change retired sandboxes: the ids of the bots that owned them. Null when none.</summary>
    private static JsonObject? Retired(List<Guid> retired) =>
        retired.Count == 0 ? null : new JsonObject { ["retired_sandbox_owner_ids"] = new JsonArray([.. retired.Select(id => (JsonNode)id)]) };

    /// <summary>
    /// Marks one bot removed, ends the sandbox shares it gives or was given, and retires its own sandbox. A share
    /// that outlived its bot would name a bot no edit can keep. The sandbox is retired, not destroyed: kept, paused,
    /// for the retention period so a person can still recover its files; the server's sweep destroys it after.
    /// </summary>
    private async Task RemoveOne(Bot bot, AuditActor actor, JsonObject? about, CancellationToken cancellationToken)
    {
        var before = new JsonObject { ["status"] = Words.Of(bot.Status) };
        bot.Status = BotStatus.Removed;
        audit.Record(actor, "bot.removed", AuditTargets.Bot, bot.Id, before, new JsonObject { ["status"] = Words.Of(BotStatus.Removed) }, about);
        await bots.RemoveSandboxSharesOf(bot.Id, cancellationToken);

        if (await sandboxes.RetireLiveForOwner(bot.Id, time.GetUtcNow() + policies.SandboxRetention(), cancellationToken))
        {
            logger.LogInformation("Bot {BotId} was removed; its sandbox is retired", bot.Id);
        }

        logger.LogInformation("Bot {BotId} is now {Status}", bot.Id, BotStatus.Removed);
    }

    /// <summary>
    /// Moves the bots directly beneath a bot being removed up beneath its parent, or to the top, each with everything
    /// beneath it. The parent's own cap on bots directly beneath it, and the space's, are checked first, and the move
    /// is refused whole when they would be exceeded. Moving up never makes a branch deeper. Each moved bot's own
    /// grants are lowered to what the removed bot could do, and one it could not use at all is taken away, so no bot
    /// of a moved branch can do more after the move than before it, and none holds more than its new parent.
    /// </summary>
    private async Task<string?> MoveUp(Bot removed, List<Bot> children, AuditActor actor, CancellationToken cancellationToken)
    {
        var newParent = removed.ParentBotId is { } parentId ? await bots.FindBot(parentId, cancellationToken) : null;

        if (newParent is not null && await FindRoomProblem(removed, newParent, children.Count, cancellationToken) is { } problem)
        {
            return problem;
        }

        var ceilings = await tools.ListEffectiveGrants(removed.Id, cancellationToken);
        var removedRules = await rules.GetRules(removed.Id, cancellationToken);

        foreach (var child in children)
        {
            await LowerGrants(child, ceilings, actor, cancellationToken);
            await CopyRules(removed, child, removedRules, actor, cancellationToken);
            await bots.MoveUp(child.Id, removed.Id, newParent?.Id, cancellationToken);
            audit.Record(
                actor,
                "bot.moved",
                AuditTargets.Bot,
                child.Id,
                new JsonObject { ["parent_bot_id"] = removed.Id },
                new JsonObject { ["parent_bot_id"] = newParent?.Id },
                new JsonObject { ["removed_bot_id"] = removed.Id });
            logger.LogInformation("Bot {BotId} moved up from beneath {RemovedBotId}", child.Id, removed.Id);
        }

        return null;
    }

    /// <summary>
    /// Why the bots beneath a removed bot cannot move up beneath its parent, or null when they can. They take the
    /// removed bot's place, so the parent's count grows by one less than the number moved; moving a single bot up
    /// never changes it, and is never refused.
    /// </summary>
    private async Task<string?> FindRoomProblem(Bot removed, Bot newParent, int moving, CancellationToken cancellationToken)
    {
        var after = await bots.CountChildren(newParent.Id, cancellationToken) - 1 + moving;
        var caps = await GetSpaceCaps(cancellationToken);
        int?[] limits = [caps.MaxChildrenPerBot, newParent.BuildLimits.MaxChildren];
        var most = limits.Min();

        return moving > 1 && most is { } cap && after > cap
            ? $"{newParent.Name} may have at most {Count(cap, "bot")} directly beneath it, so the {moving} bots beneath {removed.Name} cannot move up to it. Remove them with {removed.Name}, or remove some of them first."
            : null;
    }

    /// <summary>A moved bot's own grants, each lowered to the removed bot's effective grant, or taken away where it had none.</summary>
    private async Task LowerGrants(Bot moved, Dictionary<Guid, GrantEffect> ceilings, AuditActor actor, CancellationToken cancellationToken)
    {
        var own = await tools.ListOwnGrants(moved.Id, cancellationToken);
        var names = await tools.ListToolNames([.. own.Select(grant => grant.ToolId)], cancellationToken);

        foreach (var grant in own.Where(grant => !grant.IsDirect))
        {
            var lowered = ceilings.TryGetValue(grant.ToolId, out var ceiling) ? GrantRules.Min(grant.Effect, ceiling) : (GrantEffect?)null;

            if (lowered == grant.Effect)
            {
                continue;
            }

            var before = GrantService.Snapshot(grant);

            if (lowered is { } effect)
            {
                grant.Effect = effect;
            }
            else
            {
                tools.Remove(grant);
            }

            var about = new JsonObject { ["tool_id"] = grant.ToolId, ["tool"] = names.GetValueOrDefault(grant.ToolId, grant.ToolId.ToString()) };
            audit.Record(actor, "grant.changed", AuditTargets.Bot, moved.Id, before, GrantService.Snapshot(lowered is null ? null : grant), about);
        }
    }

    /// <summary>
    /// The removed bot's switched-on rules become the moved bot's own, ahead of the rules it already had, so a bot
    /// that moves up follows every rule it followed before. Rules switched off bound nothing and are not copied; a
    /// rule of a bot above still applies through the closure rows. Only direct children get copies.
    /// </summary>
    private Task CopyRules(
        Bot removed,
        Bot moved,
        IReadOnlyList<BotRule> removedRules,
        AuditActor actor,
        CancellationToken cancellationToken) =>
        CopyRules(moved, [.. removedRules.Where(rule => rule.Enabled).Select(rule => (removed, rule))], "removed_bot_id", actor, cancellationToken);

    /// <summary>
    /// Gives the moved bot a copy of each source rule as its own, ahead of the rules it already had and in the order
    /// given. <paramref name="fromKey"/> names, in each audit entry, the bot a copy came from.
    /// </summary>
    private async Task CopyRules(
        Bot moved,
        IReadOnlyList<(Bot Origin, BotRule Rule)> sources,
        string fromKey,
        AuditActor actor,
        CancellationToken cancellationToken)
    {
        var own = await rules.GetRules(moved.Id, cancellationToken);
        var position = 0;

        foreach (var (origin, source) in sources)
        {
            var copy = new BotRule
            {
                BotId = moved.Id,
                Name = source.Name,
                Enabled = true,
                Checkpoint = source.Checkpoint,
                Effect = source.Effect,
                Conditions = [.. source.Conditions],
                CreatedByUserId = source.CreatedByUserId,
                ManagingBotId = source.ManagingBotId,
            };
            rules.Add(copy);
            RuleService.Place(own, copy, position++);
            var about = new JsonObject
            {
                ["rule_id"] = copy.Id,
                ["copied_from_rule_id"] = source.Id,
                [fromKey] = origin.Id,
            };
            audit.Record(actor, "rule.added", AuditTargets.Bot, moved.Id, null, RuleService.Snapshot(copy), about);
        }
    }

    /// <summary>A moved bot's own grants, lowered to what its former parent could do, so it gains nothing by the move.</summary>
    private async Task LowerToFormerParent(Bot bot, AuditActor actor, CancellationToken cancellationToken)
    {
        if (bot.ParentBotId is { } formerId)
        {
            await LowerGrants(bot, await tools.ListEffectiveGrants(formerId, cancellationToken), actor, cancellationToken);
        }
    }

    /// <summary>
    /// A moved bot keeps following the switched-on rules of every former ancestor that will no longer be above it, as
    /// its own copies, highest ancestor first. A rule of a bot that stays above it still applies through the closure rows.
    /// </summary>
    private async Task CopyFormerRules(Bot bot, Bot? newParent, AuditActor actor, CancellationToken cancellationToken)
    {
        var kept = new HashSet<Guid>();

        if (newParent is not null)
        {
            foreach (var above in await bots.ListSelfAndAncestors(newParent.Id, cancellationToken))
            {
                kept.Add(above.Id);
            }
        }

        List<(Bot Origin, BotRule Rule)> lost = [];

        foreach (var above in (await bots.ListSelfAndAncestors(bot.Id, cancellationToken)).Where(above => above.Id != bot.Id && !kept.Contains(above.Id)))
        {
            lost.AddRange((await rules.GetRules(above.Id, cancellationToken)).Where(rule => rule.Enabled).Select(rule => (above, rule)));
        }

        if (lost.Count > 0)
        {
            await CopyRules(bot, lost, "former_ancestor_bot_id", actor, cancellationToken);
        }
    }

    private async Task<SpaceSettings> GetSpaceCaps(CancellationToken cancellationToken) =>
        tenant.SpaceId is { } spaceId ? (await accounts.GetSpace(spaceId, cancellationToken))?.Settings ?? new() : new();

    /// <summary>
    /// Why the space cannot hold another bot, or null when it can: its bots that have not been removed, against the
    /// deployment's cap narrowed by the space's own. The caller holds the tree lock while counting and adding.
    /// </summary>
    private async Task<string?> FindCountProblem(SpaceSettings space, CancellationToken cancellationToken)
    {
        var most = policies.MaxBots(space);
        var live = await bots.CountLiveBots(cancellationToken);

        return live >= most
            ? $"This space allows at most {Count(most, "bot")}, and already has {live}. Remove a bot to make room for another."
            : null;
    }

    private static string CopyName(string name)
    {
        const string Suffix = " copy";
        return $"{name[..Math.Min(name.Length, MaxNameLength - Suffix.Length)]}{Suffix}";
    }

    private async Task<BotChange> SetStatus(Guid id, BotStatus status, string action, AuditActor actor, CancellationToken cancellationToken)
    {
        if (await bots.GetBotForUpdate(id, cancellationToken) is not { } bot)
        {
            return BotChange.NotFound;
        }

        var before = new JsonObject { ["status"] = Words.Of(bot.Status) };
        bot.Status = status;

        if (audit.Record(actor, action, AuditTargets.Bot, bot.Id, before, new JsonObject { ["status"] = Words.Of(status) }))
        {
            logger.LogInformation("Bot {BotId} is now {Status}", bot.Id, status);
        }

        return new BotChange(bot, null) { SandboxSharedWith = await bots.ListSandboxShares(id, cancellationToken) };
    }

    private async Task<string?> FindProblem(
        Bot bot, BotEdit edit, AuditActor actor, SpaceSettings space, bool keepRetiredSheet,
        CancellationToken cancellationToken) =>
        FindTextProblem(edit)
        ?? await FindHandleProblem(bot, edit, cancellationToken)
        ?? await FindAvatarProblem(edit.Avatar, keepRetiredSheet, cancellationToken)
        ?? await FindModelProblem(edit, cancellationToken)
        ?? FindMemoryProblem(edit.MemorySettings)
        ?? FindNoteProblem(edit.MemorySettings!)
        ?? await FindSandboxProblem(bot, edit, cancellationToken)
        ?? await FindActorSandboxProblem(actor, edit, cancellationToken)
        ?? FindLooserThanDefaults(edit, space.BotDefaults)
        ?? await FindScreenReaderProblem(edit.SandboxSettings?.ScreenReader, cancellationToken)
        ?? await FindVoiceProblem(VoiceSlot.Speak, bot.Voice?.Speak, edit.Voice?.Speak, cancellationToken)
        ?? await FindVoiceProblem(VoiceSlot.Live, bot.Voice?.Live, edit.Voice?.Live, cancellationToken)
        ?? FindBuildProblem(edit.BuildLimits)
        ?? FindRunLimitProblem(edit.RunLimits, policies.Runs(space));

    private static string? FindTextProblem(BotEdit edit)
    {
        if (string.IsNullOrWhiteSpace(edit.Name) || edit.Name.Trim().Length > MaxNameLength)
        {
            return $"Give the bot a name of up to {MaxNameLength} characters.";
        }

        if (edit.DescriptionForBots.Length > MaxDescriptionLength)
        {
            return $"Keep what this bot is for under {MaxDescriptionLength} characters.";
        }

        return edit.Instructions.Length > MaxInstructionsLength
            ? $"Keep the instructions under {MaxInstructionsLength} characters."
            : null;
    }

    private async Task<string?> FindHandleProblem(Bot bot, BotEdit edit, CancellationToken cancellationToken)
    {
        var handle = edit.Handle;
        var wellFormed = handle.Length is > 0 and <= BotHandles.MaxLength
            && handle.All(character => char.IsAsciiLetterLower(character) || char.IsAsciiDigit(character) || character == '-')
            && handle[0] != '-' && handle[^1] != '-';

        if (!wellFormed)
        {
            return $"A handle is up to {BotHandles.MaxLength} lower-case letters, digits, and hyphens, and starts and ends with a letter or digit.";
        }

        return handle != bot.Handle && await bots.HandleExists(handle, bot.Id, cancellationToken)
            ? $"Another bot already uses the handle {handle}. Choose a different one."
            : null;
    }

    private async Task<string?> FindAvatarProblem(
        BotAvatar avatar,
        bool keepRetiredSheet,
        CancellationToken cancellationToken)
    {
        if (avatar.Emoji is { Length: > MaxSymbolLength })
        {
            return $"Keep the avatar symbol to {MaxSymbolLength} characters.";
        }

        if (avatar.FileId is { } fileId)
        {
            if (!await bots.FileExists(fileId, cancellationToken))
            {
                return "The avatar picture is not a file of this space.";
            }

            if (!await bots.AvatarFileExists(fileId, cancellationToken))
            {
                return "The avatar picture must be a square PNG, JPEG, or WebP file.";
            }
        }

        if (keepRetiredSheet)
        {
            return null;
        }

        if (avatar.SheetFileId is not { } sheetFileId)
        {
            return avatar.Sheet is null ? null : "Choose a sheet for the animation.";
        }

        if (avatar.Sheet is not { } sheet)
        {
            return "The animation needs a description of its frames.";
        }

        if (tenant.SpaceId is not { } spaceId)
        {
            return "The animation needs a space.";
        }

        var file = await bots.FindBotFile(sheetFileId, cancellationToken);
        if (file is null
            || file.BotId is null
            || file.ContentType != "image/png")
        {
            return "The animation sheet must be a PNG picture of this space.";
        }

        if (file.Width is not { } width
            || width <= 0
            || file.Height is not { } height
            || height <= 0)
        {
            return "The animation sheet must be a PNG picture of this space.";
        }

        var check = SpriteSheetRules.Validate(
            sheet,
            width,
            height,
            await policies.GetMaxLookFramesPerState(spaceId, cancellationToken),
            await policies.GetMaxLookFrameEdgePixels(spaceId, cancellationToken));
        return check.Refusal;
    }

    private async Task<string?> FindModelProblem(BotEdit edit, CancellationToken cancellationToken)
    {
        if (await connections.FindConnection(edit.ModelConnectionId, cancellationToken) is null)
        {
            return "Choose a model connection of this space.";
        }

        if (string.IsNullOrWhiteSpace(edit.Model) || edit.Model.Trim().Length > MaxModelLength)
        {
            return "Choose a model for the bot.";
        }

        if (edit.ModelSettings is not { } settings)
        {
            return "Web search is off, on, or automatic.";
        }

        if (settings.Temperature is < 0 or > MaxTemperature)
        {
            return $"Temperature is between 0 and {MaxTemperature}.";
        }

        // These hold for every model, known or not: a setting is copied into the audit log each time it changes.
        if (settings.MaxOutputTokens is <= 0 or > MaxAnswerTokens)
        {
            return $"The longest answer is from 1 to {MaxAnswerTokens} tokens.";
        }

        if (settings.ReasoningEffort is { Length: > MaxEffortLength })
        {
            return $"A reasoning effort is one word of up to {MaxEffortLength} characters.";
        }

        // A model the catalog does not know is taken on trust; one it knows is held to what it can do.
        var known = await connections.FindCatalogEntry(edit.ModelConnectionId, edit.Model.Trim(), cancellationToken);
        var capabilityProblem = known is null ? null : ModelSettingsRules.FindProblem(settings, known);
        return capabilityProblem ?? await fallbacks.FindProblem(
            settings.Fallbacks,
            new ModelFallback(edit.ModelConnectionId, edit.Model.Trim()),
            cancellationToken);
    }

    /// <summary>
    /// The limits on notes only narrow the server's: a note held to more than the server allows is refused, not
    /// quietly lowered.
    /// </summary>
    /// <summary>
    /// Why a space's bot defaults cannot be saved, or null when they can. Each default is held to the same checks a
    /// bot's own setting is, against the deployment and the space's limits, so no default loosens a deployment rule.
    /// <paramref name="stored"/> is what the space holds now: a voice that did not change is not checked again.
    /// </summary>
    internal async Task<string?> FindDefaultsProblem(BotDefaults defaults, BotDefaults stored, SpaceSettings space, CancellationToken cancellationToken)
    {
        if ((defaults.ModelConnectionId is null) != (defaults.Model is null))
        {
            return "Choose a default model with its connection, or leave both to each new bot.";
        }

        if (defaults.ModelConnectionId is { } connectionId)
        {
            if (await connections.FindConnection(connectionId, cancellationToken) is null)
            {
                return "Choose a model connection of this space.";
            }

            if (string.IsNullOrWhiteSpace(defaults.Model) || defaults.Model.Trim().Length > MaxModelLength)
            {
                return "Choose a default model.";
            }
        }

        if (defaults.SandboxPolicy is SandboxPolicy.Named)
        {
            return "A new bot's sandbox is none, private, or shared with the bots beneath it.";
        }

        if (defaults.SandboxNetwork is NetworkAccess.Allowlist)
        {
            return "A new bot's sandbox network is off or open. Named hosts are set on one bot.";
        }

        if (defaults.SandboxPolicy is not SandboxPolicy.None
            && await FindSandboxSettingsProblem(Guid.Empty, defaults.SandboxPolicy, defaults.StartingSandbox(), [], cancellationToken) is { } sandbox)
        {
            return sandbox;
        }

        return await FindVoiceProblem(VoiceSlot.Speak, stored.Voice?.Speak, defaults.Voice?.Speak, cancellationToken)
            ?? await FindVoiceProblem(VoiceSlot.Live, stored.Voice?.Live, defaults.Voice?.Live, cancellationToken)
            ?? FindRunLimitProblem(defaults.StartingLimits(), policies.RunsBeforeBotDefaults(space));
    }

    /// <summary>
    /// Why the bot as edited is looser than a default the space does not let bots change, or null. Every save is
    /// checked whole, whatever part changed. Locking a default brings every looser bot down to it in the same save
    /// (<see cref="BotDefaultsService.Set"/>), so a bot that was saved before passes; only a bot written some other way
    /// above the ceiling must come down before anything else of it is saved. Limits are also held at every run
    /// (<see cref="PolicyService.Runs"/>).
    /// </summary>
    private static string? FindLooserThanDefaults(BotEdit edit, BotDefaults defaults) =>
        defaults.FindLooserMemory(edit.MemorySettings!.Enabled)
        ?? defaults.FindLooserSandbox(edit.SandboxPolicy!.Value, edit.SandboxSettings!);

    // The limits a new bot starts with: the space's defaults, lowered to its maker's when a bot makes it, each held
    // under what the space allows now, so a default the deployment has since lowered past never stops a bot being made.
    private static RunLimits StartingLimits(BotDefaults defaults, RunLimits? maker, RunCeilings ceilings) =>
        new()
        {
            MaxSteps = BotDefaults.Lower(defaults.MaxSteps, maker?.MaxSteps) is { } steps
                ? Math.Min(steps, ceilings.MaxSteps)
                : null,
            MaxTokens = BotDefaults.Lower(defaults.MaxTokens, maker?.MaxTokens) is { } tokens
                ? Math.Min(tokens, ceilings.MaxTokens)
                : null,
            MaxDelegations = BotDefaults.Lower(defaults.MaxDelegations, maker?.MaxDelegations) is { } handoffs
                ? Math.Min(handoffs, ceilings.MaxDelegations)
                : null,
            MaxJudgedChecks = maker?.MaxJudgedChecks is { } checks
                ? Math.Min(checks, ceilings.MaxJudgedChecks)
                : null,
        };

    /// <summary>
    /// The model a new bot that names none starts with: the space's default while its connection is there, then the
    /// maker's when a bot makes it, then the first connection of the space with its own default model. A person and a
    /// bot making a bot get the same answer.
    /// </summary>
    internal async Task<(Guid ConnectionId, string? Model)> FindStartingModel(BotDefaults defaults, Bot? maker, CancellationToken cancellationToken)
    {
        if (defaults is { ModelConnectionId: { } connectionId, Model: { } model }
            && await connections.FindConnection(connectionId, cancellationToken) is not null)
        {
            return (connectionId, model);
        }

        if (maker is not null)
        {
            return (maker.ModelConnectionId, maker.Model);
        }

        return (await connections.ListConnections(cancellationToken)).FirstOrDefault() is { } first ? (first.Id, null) : (Guid.Empty, null);
    }

    // The space's default voice, each slot checked as a bot's own choice is. A slot that no longer holds is left to the
    // space's voice settings rather than stopping the bot being made.
    private async Task<BotVoice?> StartingVoice(BotVoice? voice, CancellationToken cancellationToken)
    {
        if (voice is null)
        {
            return null;
        }

        var speak = await FindVoiceProblem(VoiceSlot.Speak, null, voice.Speak, cancellationToken) is null ? voice.Speak : null;
        var live = await FindVoiceProblem(VoiceSlot.Live, null, voice.Live, cancellationToken) is null ? voice.Live : null;
        return speak is null && live is null ? null : new BotVoice { Speak = speak, Live = live };
    }

    private string? FindNoteProblem(MemorySettings memory)
    {
        var deployment = policies.Deployment;

        if (memory.MaxNoteCharacters is { } note && (note <= 0 || note > deployment.MaxMemoryNoteCharacters))
        {
            return $"A note may hold at most {deployment.MaxMemoryNoteCharacters} characters on this server, and more than none.";
        }

        return memory.MaxNotesCharacters is { } notes && (notes <= 0 || notes > deployment.MaxMemoryCharactersPerPerson)
            ? $"A bot's notes about one person may hold at most {deployment.MaxMemoryCharactersPerPerson} characters on this server, and more than none."
            : null;
    }

    private static string? FindMemoryProblem(MemorySettings? memory)
    {
        if (memory is null)
        {
            return "Choose how long threads are kept short: summarization or sliding_window.";
        }

        if (memory.CompactAtTokens is <= 0 or > CompactionThreshold.MaxTokens)
        {
            return $"The size at which a thread is shortened is above zero and at most {CompactionThreshold.MaxTokens} tokens.";
        }

        if (memory.CompactAtPercent is <= 0 or > CompactionThreshold.MaxPercent)
        {
            return $"The share of the model's context at which a thread is shortened is from 1 to {CompactionThreshold.MaxPercent} percent.";
        }

        return memory.KeepRecentMessages is < 0 or > MaxKeptMessages
            ? $"The number of recent messages to keep is at most {MaxKeptMessages} and cannot be negative."
            : null;
    }

    private async Task<string?> FindActorSandboxProblem(
        AuditActor actor, BotEdit edit, CancellationToken cancellationToken)
    {
        if (actor.BotId is not { } botId)
        {
            return null;
        }

        return await bots.FindBot(botId, cancellationToken) is { } maker
            ? FindMakerSandboxProblem(
                maker, edit.SandboxPolicy, edit.SandboxSettings, "This bot cannot give another bot")
            : "The bot making this change could not be found.";
    }

    private static string? FindMakerSandboxProblem(
        Bot maker, SandboxPolicy? policy, SandboxSettings? settings, string refusalPrefix)
    {
        if (policy is { } requestedPolicy
            && BotDefaults.Reach(requestedPolicy) > BotDefaults.Reach(maker.SandboxPolicy))
        {
            return $"{refusalPrefix} a sandbox shared more widely than its own.";
        }

        if (settings is { } requested
            && BotDefaults.Reach(requested.Network) > BotDefaults.Reach(maker.SandboxSettings.Network))
        {
            return $"{refusalPrefix} more sandbox network access than its own.";
        }

        return settings is { Desktop: true } && !maker.SandboxSettings.Desktop
            ? $"{refusalPrefix} a screen when its own sandbox has none."
            : null;
    }

    private Task<string?> FindSandboxProblem(Bot bot, BotEdit edit, CancellationToken cancellationToken)
    {
        if (edit.SandboxPolicy is not { } policy)
        {
            return Task.FromResult<string?>("A sandbox is none, private, subtree, or named.");
        }

        if (edit.SandboxSettings is not { } settings)
        {
            return Task.FromResult<string?>("Sandbox network access is off, allowlist, or open.");
        }

        return FindSandboxSettingsProblem(bot.Id, policy, settings, edit.SandboxSharedWith, cancellationToken);
    }

    private string? FindProviderProblem(SandboxSettings settings)
    {
        if (settings.Desktop && !sandboxProvider.OffersDesktop)
        {
            return "This server's sandbox provider has no sandboxes with a screen. Turn Desktop off.";
        }

        if (sandboxProvider.OffersNetwork(settings.Network))
        {
            return null;
        }

        // Only the settings the provider has, and the operator allows, are named as the way out.
        var open = sandboxProvider.OffersNetwork(NetworkAccess.Open) && policies.Deployment.AllowOpenSandboxNetwork;
        var named = sandboxProvider.OffersNetwork(NetworkAccess.Allowlist);

        return settings.Network is NetworkAccess.Allowlist
            ? $"This server's sandbox provider cannot limit a sandbox to named hosts. Choose {(open ? "Off or Open" : "Off")}."
            : $"This server's sandbox provider cannot give a sandbox the open internet. Choose {(named ? "Off or Named hosts" : "Off")}.";
    }

    private async Task<string?> FindSandboxSettingsProblem(
        Guid botId,
        SandboxPolicy policy,
        SandboxSettings settings,
        IReadOnlyList<Guid> sandboxSharedWith,
        CancellationToken cancellationToken)
    {
        // The deployment caps both: a running sandbox costs the operator money, and open egress is the operator's
        // liability on a shared server. Limits only narrow, so a setting past them is refused, not quietly lowered.
        var mostIdleMinutes = policies.Deployment.MaxSandboxIdleMinutes;

        if (settings.IdleTimeoutMinutes is <= 0 || settings.IdleTimeoutMinutes > mostIdleMinutes)
        {
            return $"A sandbox stops after 1 to {mostIdleMinutes} idle minutes on this server.";
        }

        if (settings.Network is NetworkAccess.Open && !policies.Deployment.AllowOpenSandboxNetwork)
        {
            return "This server does not let a sandbox reach the open internet. Choose Off or Named hosts.";
        }

        // A sandbox with a screen is a far larger machine; where the operator has not allowed one, it is refused.
        if (settings.Desktop && !policies.Deployment.AllowDesktopSandboxes)
        {
            return "This server does not offer sandboxes with a screen. Turn Desktop off.";
        }

        // After the operator's rules, what the server's provider can do: a setting it would refuse at first use is
        // refused now, while the person is still in the editor.
        if (FindProviderProblem(settings) is { } providerProblem)
        {
            return providerProblem;
        }

        // The size is a larger or smaller machine for the operator to pay for, so the same ceilings bind a custom one.
        if (SandboxSizePolicy.FindProblem(
                settings, sandboxProvider.Capabilities, policies.Deployment.MaxSandboxCpu, policies.Deployment.MaxSandboxMemoryMb) is { } sizeProblem)
        {
            return sizeProblem;
        }

        if (settings.AllowedHosts.Count > MaxAllowedHosts)
        {
            return $"A sandbox may reach at most {MaxAllowedHosts} named hosts.";
        }

        // A list in a request can hold a null where a name should be; that is refused like any other entry that is no host.
        var unreadable = settings.AllowedHosts
            .Select((host, index) => (Host: host, Index: index))
            .FirstOrDefault(entry => string.IsNullOrWhiteSpace(entry.Host) || Uri.CheckHostName(entry.Host.Trim()) is not UriHostNameType.Dns, (Host: string.Empty, Index: -1));

        if (unreadable.Index >= 0)
        {
            var named = string.IsNullOrWhiteSpace(unreadable.Host) ? "A blank entry" : unreadable.Host;
            return $"{named} is not a host name. Write it like example.com, with no address scheme or path.";
        }

        if (policy is not SandboxPolicy.Named)
        {
            return null;
        }

        var others = sandboxSharedWith.Distinct().ToList();

        if (others.Contains(botId))
        {
            return "A bot always has its own sandbox. Choose other bots to share it with.";
        }

        return await bots.CountBots(others, cancellationToken) != others.Count
            ? "A sandbox can be shared only with bots of this space."
            : null;
    }

    /// <summary>
    /// A model that reads the screen for the bot must be one of this space's, and one the catalog says reads images:
    /// a model that cannot would describe nothing, and one DroverHand knows nothing about is not trusted to.
    /// </summary>
    private async Task<string?> FindScreenReaderProblem(ScreenReader? reader, CancellationToken cancellationToken)
    {
        if (reader is null)
        {
            return null;
        }

        if (string.IsNullOrWhiteSpace(reader.Model) || reader.Model.Trim().Length > MaxModelLength)
        {
            return "Choose a model to read the screen, or let the bot's own model do it.";
        }

        if (await connections.FindConnection(reader.ModelConnectionId, cancellationToken) is null)
        {
            return "The model chosen to read the screen is not on a model connection of this space. Choose another, or let the bot's own model do it.";
        }

        var model = reader.Model.Trim();
        return await connections.FindCatalogEntry(reader.ModelConnectionId, model, cancellationToken) switch
        {
            null => $"DroverHand does not know whether {model} can read images, so it cannot read the screen. Choose a model its connection lists as reading images.",
            { EffectiveCapabilities.Vision: false } known => $"{known.DisplayName} cannot read images, so it cannot read the screen. Choose a model that can.",
            _ => null,
        };
    }

    /// <summary>
    /// A bot's own voice must be a model of this space that its catalog offers for that slot, as the space's voice
    /// settings must. Anything else would leave the bot silent, or speaking through a model nobody marked for it. A
    /// choice that did not change is not checked again: one whose model was unmarked since falls back to the space's
    /// voice when it is used, and must not stop every other edit of the bot.
    /// </summary>
    private async Task<string?> FindVoiceProblem(VoiceSlot slot, VoiceChoice? stored, VoiceChoice? choice, CancellationToken cancellationToken)
    {
        if (choice is null || choice == stored)
        {
            return null;
        }

        if (choice.Model is not { Length: > 0 and <= MaxModelLength })
        {
            return "Choose a model for the bot's voice, or let it use the space's.";
        }

        if (choice.Voice is { Length: > MaxVoiceLength } || choice.Voice?.Any(char.IsControl) == true)
        {
            return "That is not a voice name.";
        }

        if (await connections.FindConnection(choice.ConnectionId, cancellationToken) is null)
        {
            return "The model chosen for the bot's voice is not on a model connection of this space. Choose another, or let it use the space's.";
        }

        return await connections.FindCatalogEntry(choice.ConnectionId, choice.Model, cancellationToken) is { State: AvailabilityState.Available } entry
            && entry.EffectiveCapabilities.Fills(slot)
            ? null
            : slot is VoiceSlot.Speak
                ? $"{choice.Model} is not marked as reading aloud. Mark it under Models first, or let the bot use the space's voice."
                : $"{choice.Model} is not marked as holding live calls. Mark it under Models first, or let the bot use the space's voice.";
    }

    private static string? FindBuildProblem(BuildLimits limits) =>
        limits.MaxChildren is < 0 or > MaxBuildLimit || limits.MaxDepthBelow is < 0 or > MaxBuildLimit
            ? $"A build limit is a whole number from 0 to {MaxBuildLimit}."
            : null;

    /// <summary>
    /// A bot's own limit only lowers its space's, so one above the space's is refused in words, not stored and
    /// silently ignored. A run makes at least one model call; a bot may be kept from handing work over at all.
    /// </summary>
    private static string? FindRunLimitProblem(RunLimits limits, RunCeilings space) =>
        limits switch
        {
            { MaxSteps: { } steps } when steps < 1 || steps > space.MaxSteps => space.MaxSteps is int.MaxValue
                ? "The limit on model calls is a whole number of 1 or more."
                : $"The limit on model calls is a whole number from 1 to {space.MaxSteps}, the most this space allows.",
            { MaxTokens: { } tokens } when tokens < 1 || tokens > space.MaxTokens => space.MaxTokens is int.MaxValue
                ? "The limit on tokens is a whole number of 1 or more."
                : $"The limit on tokens is a whole number from 1 to {space.MaxTokens:N0}, the most this space allows.",
            { MaxDelegations: { } delegations } when delegations < 0 || delegations > space.MaxDelegations => space.MaxDelegations is int.MaxValue
                ? "The limit on handoffs is a whole number of 0 or more."
                : $"The limit on handoffs is a whole number from 0 to {space.MaxDelegations}, the most this space allows.",
            { MaxJudgedChecks: { } checks } when checks < 0 || checks > space.MaxJudgedChecks => space.MaxJudgedChecks is int.MaxValue
                ? "The limit on rule checks is a whole number of 0 or more."
                : $"The limit on rule checks is a whole number from 0 to {space.MaxJudgedChecks}, the most this space allows.",
            _ => null,
        };

    /// <summary>
    /// Why a bot cannot be added beneath this parent, or null when it can: the space's caps on depth and on bots
    /// beneath one bot, the parent's own limit on its children, and each bot above's limit on how deep beneath it
    /// the tree may go. A cap left empty does not limit.
    /// </summary>
    private async Task<string?> FindTreeProblem(
        Bot parent, int levels, SpaceSettings caps, CancellationToken cancellationToken)
    {
        var depth = parent.Depth + 1 + levels;

        if (caps.MaxBotDepth is { } maxDepth && depth > maxDepth)
        {
            return $"This space allows bots at most {Count(maxDepth, "level")} below the top, so {parent.Name} cannot have a bot beneath it.";
        }

        var children = await bots.CountChildren(parent.Id, cancellationToken);

        if (caps.MaxChildrenPerBot is { } maxChildren && children >= maxChildren)
        {
            return $"This space allows at most {Count(maxChildren, "bot")} directly beneath one bot, and {parent.Name} already has {children}.";
        }

        if (parent.BuildLimits.MaxChildren is { } ownMax && children >= ownMax)
        {
            return $"{parent.Name} may have at most {Count(ownMax, "bot")} directly beneath it, and already has {children}.";
        }

        var limiting = (await bots.ListSelfAndAncestors(parent.Id, cancellationToken))
            .FirstOrDefault(above => above.BuildLimits.MaxDepthBelow is { } below && depth - above.Depth > below);

        return limiting is { BuildLimits.MaxDepthBelow: { } limit }
            ? $"{limiting.Name} allows bots at most {Count(limit, "level")} beneath it."
            : null;
    }

    private static string Count(int count, string noun) => count == 1 ? $"1 {noun}" : $"{count} {noun}s";

    /// <summary>Places the bot in the tree and gives it its starting tools, as far as its parent holds them.</summary>
    private async Task<List<(string Tool, ToolGrant Grant)>> AddToTree(
        Bot bot,
        Bot? parent,
        AuditActor maker,
        IReadOnlyList<WantedGrant> additionalGrants,
        CancellationToken cancellationToken)
    {
        var builtins = await catalog.EnsureBuiltins(cancellationToken);

        if (parent is null)
        {
            bots.AddRootBot(bot);
            return await GrantDefaultTools(bot, builtins, maker, null, additionalGrants, cancellationToken);
        }

        await bots.AddChildBot(bot, cancellationToken);
        var ceilings = await tools.ListEffectiveGrants(parent.Id, cancellationToken);
        return await GrantDefaultTools(bot, builtins, maker, ceilings, additionalGrants, cancellationToken);
    }

    /// <summary>
    /// Grants the tools every new bot starts with, plus any additional tools requested at creation. With
    /// <paramref name="ceilings"/>, the parent's effective grants, a tool the parent lacks is left out and one it
    /// holds lower is lowered to match: a child never starts above its parent. A bot at the top also gets the crew
    /// tools as ask, where this server allows bots to build bots.
    /// </summary>
    private async Task<List<(string Tool, ToolGrant Grant)>> GrantDefaultTools(
        Bot bot,
        IReadOnlyList<Tool> builtins,
        AuditActor maker,
        Dictionary<Guid, GrantEffect>? ceilings,
        IReadOnlyList<WantedGrant> additionalGrants,
        CancellationToken cancellationToken)
    {
        List<(string Tool, ToolGrant Grant)> granted = [];
        Dictionary<Guid, ToolGrant> byToolId = [];

        foreach (var tool in builtins)
        {
            if (StartingEffect(tool.Name, atTheTop: ceilings is null) is not { } standard)
            {
                continue;
            }

            if (ceilings is not null && (!ceilings.TryGetValue(tool.Id, out var ceiling) || ceiling is GrantEffect.Deny))
            {
                continue;
            }

            var grant = new ToolGrant
            {
                BotId = bot.Id,
                ToolId = tool.Id,
                Effect = ceilings is null ? standard : GrantRules.Min(standard, ceilings[tool.Id]),
                GrantedByUserId = maker.UserId,
                GrantedByBotId = maker.BotId,
            };
            var stored = tools.AddOrUpdateDefaultGrant(grant);
            granted.Add((tool.Name, stored));
            byToolId[tool.Id] = stored;
        }

        if (additionalGrants.Count == 0)
        {
            return granted;
        }

        Dictionary<Guid, Tool> allTools = [];

        foreach (var tool in builtins)
        {
            allTools[tool.Id] = tool;
        }

        foreach (var tool in await tools.ListConnectionTools(cancellationToken))
        {
            allTools[tool.Id] = tool;
        }

        List<Guid> extraConnectionToolIds =
        [
            .. additionalGrants
                .Where(wanted => wanted.Effect is not null && allTools.TryGetValue(wanted.ToolId, out var found) && found.ToolConnectionId is not null)
                .Select(wanted => wanted.ToolId)
                .Distinct(),
        ];
        var needingReview = extraConnectionToolIds.Count == 0
            ? []
            : await toolConnections.ListToolsNeedingReview(extraConnectionToolIds, cancellationToken);

        foreach (var wanted in additionalGrants)
        {
            if (wanted.Effect is not { } wantedEffect || !allTools.TryGetValue(wanted.ToolId, out var tool))
            {
                continue;
            }

            if (ceilings is not null && (!ceilings.TryGetValue(tool.Id, out var ceiling) || ceiling is GrantEffect.Deny))
            {
                continue;
            }

            var effect = ceilings is null ? wantedEffect : GrantRules.Min(wantedEffect, ceilings[tool.Id]);

            if (catalog.AlwaysAsks(tool) && effect is GrantEffect.Allow)
            {
                effect = GrantEffect.Ask;
            }

            if (byToolId.TryGetValue(tool.Id, out var existing))
            {
                if (effect > existing.Effect)
                {
                    existing.Effect = effect;
                }

                continue;
            }

            var reviewState = tool.ReviewedDefinition is not null || needingReview.Contains(tool.Id)
                ? ReviewState.NeedsReview
                : ReviewState.Current;
            var grant = new ToolGrant
            {
                BotId = bot.Id,
                ToolId = tool.Id,
                Effect = effect,
                IsDirect = false,
                ReviewState = reviewState,
                GrantedByUserId = maker.UserId,
                GrantedByBotId = maker.BotId,
            };
            var stored = tools.AddOrUpdateDefaultGrant(grant);
            granted.Add((tool.Name, stored));
            byToolId[tool.Id] = stored;
        }

        return granted;
    }

    /// <summary>The effect a new bot starts with on a built-in tool, or null when it starts without the tool.</summary>
    private GrantEffect? StartingEffect(string toolName, bool atTheTop)
    {
        if (BuiltinTools.GrantedToNewBots.Contains(toolName, StringComparer.Ordinal))
        {
            return GrantEffect.Allow;
        }

        if (AutomationTools.AskedByDefault.Contains(toolName, StringComparer.Ordinal))
        {
            return GrantEffect.Ask;
        }

        return atTheTop
            && policies.Deployment.AllowBotsBuildingBots
            && BuiltinTools.AskedOfNewTopBots.Contains(toolName, StringComparer.Ordinal)
                ? GrantEffect.Ask
                : null;
    }

    /// <summary>
    /// Gives the copy the source's own grants, each with its review state, so a copy is never a way past a review.
    /// The copy stands alone at the root, so a grant the source's parent holds lower, or not at all, is lowered or
    /// left out: the copy never gets more than the source could really do.
    /// </summary>
    private async Task<List<(string Tool, ToolGrant Grant)>> CopyGrants(Bot source, Bot copy, Guid actorUserId, CancellationToken cancellationToken)
    {
        var own = await tools.ListOwnGrants(source.Id, cancellationToken);
        var ceilings = source.ParentBotId is { } parentId ? await tools.ListEffectiveGrants(parentId, cancellationToken) : null;
        var names = await tools.ListToolNames([.. own.Select(grant => grant.ToolId)], cancellationToken);
        List<(string Tool, ToolGrant Grant)> granted = [];

        foreach (var held in own)
        {
            if (!held.IsDirect && ceilings is not null && !ceilings.ContainsKey(held.ToolId))
            {
                continue;
            }

            var grant = new ToolGrant
            {
                BotId = copy.Id,
                ToolId = held.ToolId,
                Effect = held.IsDirect || ceilings is null ? held.Effect : GrantRules.Min(held.Effect, ceilings[held.ToolId]),
                ReviewState = held.ReviewState,
                GrantedByUserId = actorUserId,
            };
            tools.Add(grant);
            granted.Add((names.GetValueOrDefault(held.ToolId, held.ToolId.ToString()), grant));
        }

        return granted;
    }

    // The handle a name makes, with a number added while another bot holds it. A bot being renamed does not count
    // against itself.
    private async Task<string> FindFreeHandle(string name, Guid? exceptBotId, CancellationToken cancellationToken)
    {
        var stem = BotHandles.Stem(name);
        var handle = stem;

        for (var suffix = 2; await HandleTaken(handle, exceptBotId, cancellationToken); suffix++)
        {
            handle = $"{stem}-{suffix}";
        }

        return handle;
    }

    private Task<bool> HandleTaken(string handle, Guid? exceptBotId, CancellationToken cancellationToken) =>
        exceptBotId is { } id
            ? bots.HandleExists(handle, id, cancellationToken)
            : bots.HandleExists(handle, cancellationToken);

    #endregion
}
