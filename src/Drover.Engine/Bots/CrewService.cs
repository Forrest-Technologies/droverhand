namespace Drover.Engine.Bots;

/// <summary>A bot to add to a crew, as a crew tool's call asks for it. Null <see cref="ParentBotId"/> is the calling bot.</summary>
public sealed record CrewAddition(
    string Name,
    string Description,
    string Instructions,
    Guid? ParentBotId,
    string? Model = null,
    string? Connection = null,
    IReadOnlyList<string>? Tools = null);

/// <summary>What a crew tool's call changes on a bot. A null part is left as it is.</summary>
public sealed record CrewChange(
    string? Name,
    string? Description,
    string? Instructions,
    BotStatus? Status,
    string? Model = null,
    string? Connection = null,
    IReadOnlyList<string>? Tools = null);

/// <summary>A bot created or updated through the crew tools, with its resolved model, connection, and active tools.</summary>
public sealed record CrewBotResult(
    Bot Bot,
    string ConnectionName,
    string ModelDisplayName,
    IReadOnlyList<string> Tools);


/// <summary>
/// What a bot may do to the bots beneath it, through the crew tools. Every check is made here, on the server, from
/// the run's own bot and the run's person, never from anything the model wrote: a bot acts only on bots strictly
/// beneath it, only where this server lets bots build bots, and only with the authority of its run's person, who
/// must be able to do the same through the API. Each change goes through <see cref="BotService"/> and
/// <see cref="GrantService"/>, the path a person's change takes, so the same caps, limits, grant ceilings, and audit
/// entries apply; the entry names the bot as the actor and the person it acted for. A refusal is a
/// <see cref="BuiltinToolException"/> in plain words, thrown inside the caller's tenant scope, so nothing of a refused
/// call is saved.
/// </summary>
public sealed class CrewService(
    BotRepository bots,
    BotService botService,
    AccountRepository accounts,
    TenantContext tenant,
    PolicyService policies,
    ConversationModels models,
    ModelConnectionRepository modelConnections,
    ToolCatalog catalog,
    ToolRepository tools,
    ToolConnectionRepository toolConnections,
    GrantService grantService,
    SandboxAvailability sandboxAvailability,
    IEnumerable<BuiltinTool> builtins,
    ILogger<CrewService> logger)
{
    #region Public Methods

    /// <summary>Refuses a computer tool request before approval when the server cannot give it a screen.</summary>
    public async Task<string?> DesktopGrantRefusal(
        Guid botId,
        IReadOnlyList<string> requested,
        Guid? parentId,
        Guid? targetId,
        CancellationToken cancellationToken)
    {
        if (policies.Deployment.AllowDesktopSandboxes && sandboxAvailability.OffersDesktop)
        {
            return null;
        }

        if (targetId is { } target)
        {
            if (target == botId
                || !await bots.IsBeneath(target, botId, cancellationToken)
                || await bots.FindBot(target, cancellationToken) is not { Status: not BotStatus.Removed } changed)
            {
                return null;
            }

            parentId = changed.ParentBotId;
        }

        var visibleParent = parentId is { } parent && await bots.IsBeneath(parent, botId, cancellationToken)
            ? parent
            : botId;
        var resolved = await ResolveToolsForApproval(
            botId, visibleParent, requested, cancellationToken, includeMatchesOnError: true);
        var computer = resolved.Tools.FirstOrDefault(tool =>
            tool.SourceKind is ToolSourceKind.Builtin && ComputerTools.IsComputerTool(tool.Name));
        return computer is not null
            ? FindDesktopPolicyProblem(computer.Name)
            : null;
    }

    /// <summary>Every bot beneath the calling bot that has not been removed, nearest first.</summary>
    public async Task<List<Bot>> List(Guid botId, CancellationToken cancellationToken)
    {
        await CheckCaller(botId, changesBots: false, cancellationToken);
        return await bots.ListDescendants(botId, cancellationToken);
    }

    /// <summary>
    /// Makes a bot beneath the calling bot, or beneath a bot already beneath it. Uses the requested model and
    /// connection when specified (the space's default model when omitted, or the calling bot's without one), and grants any requested tools
    /// bounded by what the calling bot and parent are allowed to grant.
    /// </summary>
    public async Task<CrewBotResult> Add(Guid botId, CrewAddition addition, CancellationToken cancellationToken)
    {
        var (caller, actor) = await CheckCaller(botId, changesBots: true, cancellationToken);
        var parentId = addition.ParentBotId ?? botId;

        if (parentId != botId)
        {
            await RequireBeneath(botId, parentId, cancellationToken);
        }

        var parent = parentId == botId
            ? caller
            : await bots.FindBot(parentId, cancellationToken) ?? throw new BuiltinToolException(NotBeneath(parentId));

        var resolvedModel = await ResolveModelForAddition(caller, addition, cancellationToken);
        var preparedTools = await PrepareToolGrants(caller, parent, addition.Tools, cancellationToken);

        var sandboxPolicy = preparedTools.NeedsSandbox || preparedTools.NeedsDesktop ? SandboxPolicy.Private : (SandboxPolicy?)null;
        var sandboxSettings = preparedTools.NeedsDesktop
            ? new SandboxSettings { Desktop = true, ScreenReader = ScreenReaderFor(resolvedModel.Entry, parent, caller) }
            : null;

        var request = new NewBot(
            addition.Name,
            addition.Description,
            addition.Instructions,
            resolvedModel.ConnectionId,
            resolvedModel.Model,
            parentId)
        {
            SandboxPolicy = sandboxPolicy,
            SandboxSettings = sandboxSettings,
            AdditionalGrants = preparedTools.Grants,
        };
        var made = await botService.Create(request, actor, cancellationToken);

        if (made.Bot is not { } bot)
        {
            throw new BuiltinToolException(made.Problem ?? NotBeneath(parentId));
        }

        logger.LogInformation("Bot {BotId} made bot {NewBotId}", botId, bot.Id);
        return new(bot, resolvedModel.ConnectionName, resolvedModel.DisplayName, made.GrantedTools);
    }

    /// <summary>
    /// What a person approving a new bot should see beside the call's arguments: the resolved model (and connection
    /// when selected), the requested tools and capabilities when any are asked for, and the name of the bot it will go
    /// beneath. A parent that is not the caller or beneath it is not named; the call itself is refused for it.
    /// </summary>
    public async Task<IReadOnlyList<ToolApprovalDetail>> DescribeAddition(Guid botId, CrewAddition addition, CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is not { } caller)
        {
            return [];
        }

        var startingModel = (await FindDefaultModel(cancellationToken))?.Model ?? caller.Model;
        var modelDetail = await DescribeModelForApproval(startingModel, addition.Model, addition.Connection, preferredModel: null, cancellationToken);
        List<ToolApprovalDetail> details = [new(ToolApprovalRequested.ModelDetail, modelDetail)];

        if (addition.Tools is { Count: > 0 })
        {
            var parentId = addition.ParentBotId ?? botId;
            var parentVisible = parentId == botId || await bots.IsBeneath(parentId, botId, cancellationToken);
            var toolsDetail = await DescribeToolsForApproval(
                botId,
                parentVisible ? parentId : botId,
                addition.Tools,
                currentSandboxPolicy: SandboxPolicy.None,
                currentDesktop: false,
                cancellationToken);

            if (!string.IsNullOrWhiteSpace(toolsDetail))
            {
                details.Add(new(ToolApprovalRequested.ToolsDetail, toolsDetail));
            }
        }

        var parent = addition.ParentBotId is not { } id || id == botId
            ? caller
            : await bots.IsBeneath(id, botId, cancellationToken) ? await bots.FindBot(id, cancellationToken) : null;

        if (parent is not null)
        {
            details.Add(new(ToolApprovalRequested.BeneathDetail, parent.Name));
        }

        return details;
    }

    /// <summary>
    /// Changes a bot beneath the caller: its name, what it is for, instructions, model/connection, tool grants, or
    /// whether it is paused.
    /// </summary>
    public async Task<CrewBotResult> Change(Guid botId, Guid targetId, CrewChange change, CancellationToken cancellationToken)
    {
        var (caller, actor) = await CheckCaller(botId, changesBots: true, cancellationToken);
        await RequireBeneath(botId, targetId, cancellationToken);
        var current = await botService.FindBotView(targetId, cancellationToken) ?? throw new BuiltinToolException(NotBeneath(targetId));
        var target = current.Bot;
        var parent = target.ParentBotId is { } parentId
            ? await bots.FindBot(parentId, cancellationToken) ?? throw new BuiltinToolException(NotBeneath(targetId))
            : caller;

        var resolvedModel = await ResolveModelForChange(target, change, cancellationToken);
        var preparedTools = await PrepareToolGrants(caller, parent, change.Tools, cancellationToken);

        var needsSandboxUpdate = (preparedTools.NeedsSandbox || preparedTools.NeedsDesktop)
            && target.SandboxPolicy is SandboxPolicy.None;
        var needsDesktopUpdate = preparedTools.NeedsDesktop && !target.SandboxSettings.Desktop;
        var needsModelUpdate = change.Model is not null || change.Connection is not null;
        var needsDefinitionUpdate = change.Name is not null
            || change.Description is not null
            || change.Instructions is not null
            || needsModelUpdate
            || needsSandboxUpdate
            || needsDesktopUpdate;

        var changed = target;

        if (needsDefinitionUpdate)
        {
            var edit = EditOf(current, change, resolvedModel, parent, caller, needsSandboxUpdate, needsDesktopUpdate);
            changed = Accepted(await botService.Update(targetId, edit, actor, cancellationToken), targetId);
        }

        IReadOnlyList<BotToolView>? updatedGrants = null;

        if (preparedTools.Grants.Count > 0)
        {
            var grantResult = await grantService.SetBotGrants(targetId, preparedTools.Grants, actor, cancellationToken);

            if (grantResult.Tools is null)
            {
                throw new BuiltinToolException(grantResult.Problem ?? NotBeneath(targetId));
            }

            updatedGrants = grantResult.Tools;
        }

        changed = change.Status switch
        {
            BotStatus.Paused => Accepted(await botService.Pause(targetId, actor, cancellationToken), targetId),
            BotStatus.Active => Accepted(await botService.Resume(targetId, actor, cancellationToken), targetId),
            _ => changed,
        };

        var activeTools = await ListActiveOwnToolNames(targetId, updatedGrants, cancellationToken);
        return new(changed, resolvedModel.ConnectionName, resolvedModel.DisplayName, activeTools);
    }

    /// <summary>
    /// True when a <c>crew.change</c> call requests one or more gated tools (such as computer use, sandbox,
    /// <c>AlwaysAsks</c>, <c>Ask</c>-granted, or connected write tools), so it waits for a person's single approval
    /// even when <c>crew.change</c> itself is set to allow. Returns false for invalid or disallowed requests so the
    /// tool runs and reports its refusal immediately.
    /// </summary>
    public async Task<bool> ChangeRequiresApproval(Guid botId, Guid targetId, CrewChange change, CancellationToken cancellationToken)
    {
        if (change.Tools is not { Count: > 0 } || !policies.Deployment.AllowBotsBuildingBots)
        {
            return false;
        }

        if (targetId == botId || !await bots.IsBeneath(targetId, botId, cancellationToken))
        {
            return false;
        }

        if (await bots.FindBot(botId, cancellationToken) is not { Status: BotStatus.Active } caller
            || await bots.FindBot(targetId, cancellationToken) is not { Status: not BotStatus.Removed, ParentBotId: { } parentId })
        {
            return false;
        }

        var parent = parentId == botId ? caller : await bots.FindBot(parentId, cancellationToken);

        if (parent is null)
        {
            return false;
        }

        var loaded = await LoadToolCatalog(ensureBuiltins: false, cancellationToken);
        var callerCeilings = await tools.ListEffectiveGrants(caller.Id, cancellationToken);
        var parentCeilings = parent.Id == caller.Id ? callerCeilings : await tools.ListEffectiveGrants(parent.Id, cancellationToken);
        var grantableIds = GrantableIds(callerCeilings, parentCeilings);
        var resolved = CrewMatching.ResolveTools(change.Tools, loaded.AllTools, loaded.ConnectionsById, loaded.McpModelNames, grantableIds);

        if (resolved.Problem is not null || resolved.Tools.Count == 0)
        {
            return false;
        }

        var anyGated = false;

        foreach (var tool in resolved.Tools)
        {
            if (ValidateToolGrant(tool, caller, parent, callerCeilings, parentCeilings, loaded.ConnectionsById) is not { Problem: null, Effect: { } effect })
            {
                return false;
            }

            var connection = tool.ToolConnectionId is { } connectionId ? loaded.ConnectionsById.GetValueOrDefault(connectionId) : null;

            if (IsGatedTool(tool, effect, connection))
            {
                anyGated = true;
            }
        }

        return anyGated;
    }

    /// <summary>What a person approving a <c>crew.change</c> call should see beside its arguments.</summary>
    public async Task<IReadOnlyList<ToolApprovalDetail>> DescribeChange(Guid botId, Guid targetId, CrewChange change, CancellationToken cancellationToken)
    {
        if (targetId == botId
            || !await bots.IsBeneath(targetId, botId, cancellationToken)
            || await bots.FindBot(targetId, cancellationToken) is not { Status: not BotStatus.Removed } target)
        {
            return [];
        }

        List<ToolApprovalDetail> details = [new(ToolApprovalRequested.BotDetail, target.Name)];

        if (change.Model is not null || change.Connection is not null)
        {
            var modelDetail = await DescribeModelForApproval(target.Model, change.Model, change.Connection, preferredModel: target.Model, cancellationToken);
            details.Add(new(ToolApprovalRequested.ModelDetail, modelDetail));
        }

        if (change.Tools is { Count: > 0 })
        {
            var toolsDetail = await DescribeToolsForApproval(
                botId,
                target.ParentBotId ?? botId,
                change.Tools,
                target.SandboxPolicy,
                target.SandboxSettings.Desktop,
                cancellationToken);

            if (!string.IsNullOrWhiteSpace(toolsDetail))
            {
                details.Add(new(ToolApprovalRequested.ToolsDetail, toolsDetail));
            }
        }

        return details;
    }

    /// <summary>
    /// Removes a bot beneath the caller, as a person's remove does: its sandbox is retired, its history kept. A bot
    /// with bots beneath it needs the person's choice for them, and without one the model is told to ask for it.
    /// </summary>
    public async Task<BotChange> Remove(Guid botId, Guid targetId, BotsBeneath? beneath, CancellationToken cancellationToken)
    {
        var (_, actor) = await CheckCaller(botId, changesBots: true, cancellationToken);
        await RequireBeneath(botId, targetId, cancellationToken);
        var change = await botService.Remove(targetId, beneath, actor, cancellationToken);

        // Without a choice the one refusal a remove has is that the bot has bots beneath it.
        if (change.Problem is { } problem && beneath is null)
        {
            throw new BuiltinToolException(
                $"{problem} Ask the person which they want, then call crew_remove again with beneath set to remove or keep.");
        }

        if (change.Bot is null)
        {
            throw new BuiltinToolException(change.Problem ?? NotBeneath(targetId));
        }

        logger.LogInformation("Bot {BotId} removed bot {RemovedBotId}", botId, targetId);
        return change;
    }

    #endregion

    #region Models And Tools

    private async Task<ResolvedModel> ResolveModelForAddition(Bot caller, CrewAddition addition, CancellationToken cancellationToken)
    {
        if (addition.Model is null && addition.Connection is null)
        {
            // A bot made by a bot starts from the space's default model, as one a person makes does; without one, from its maker's.
            var (connectionId, model) = await FindDefaultModel(cancellationToken) ?? (caller.ModelConnectionId, caller.Model);
            return await DescribeStoredModel(connectionId, model, cancellationToken);
        }

        return await ResolveRequestedModel(addition.Model, addition.Connection, preferredModel: null, cancellationToken);
    }

    // The space's default model for new bots, when it has one on a connection that is still there.
    private async Task<(Guid ConnectionId, string Model)?> FindDefaultModel(CancellationToken cancellationToken)
    {
        if (tenant.SpaceId is not { } spaceId
            || await accounts.GetSpace(spaceId, cancellationToken) is not { Settings.BotDefaults: { ModelConnectionId: { } connectionId, Model: { } model } }
            || await modelConnections.FindConnection(connectionId, cancellationToken) is null)
        {
            return null;
        }

        return (connectionId, model);
    }

    private async Task<ResolvedModel> ResolveModelForChange(Bot target, CrewChange change, CancellationToken cancellationToken)
    {
        if (change.Model is null && change.Connection is null)
        {
            return await DescribeStoredModel(target.ModelConnectionId, target.Model, cancellationToken);
        }

        return await ResolveRequestedModel(change.Model, change.Connection, target.Model, cancellationToken);
    }

    private async Task<ResolvedModel> DescribeStoredModel(Guid connectionId, string model, CancellationToken cancellationToken)
    {
        var connection = await modelConnections.FindConnection(connectionId, cancellationToken);
        var entry = await modelConnections.FindCatalogEntry(connectionId, model, cancellationToken);
        var displayName = string.IsNullOrWhiteSpace(entry?.DisplayName) ? model : entry.DisplayName;
        return new(connectionId, connection?.Name ?? string.Empty, model, displayName, entry);
    }

    private async Task<ResolvedModel> ResolveRequestedModel(
        string? modelQuery,
        string? connectionQuery,
        string? preferredModel,
        CancellationToken cancellationToken)
    {
        var snapshot = await models.ListUsableModels(cancellationToken);
        var resolved = CrewMatching.ResolveModel(snapshot, modelQuery, connectionQuery, preferredModel);

        if (resolved.UnusableConnection is { } unusable)
        {
            var reason = await models.FindConnectionProblem(unusable, cancellationToken)
                ?? $"The model connection {unusable.Name} is not usable.";
            throw new BuiltinToolException(reason);
        }

        if (resolved.Selected is not { } selected)
        {
            throw new BuiltinToolException(resolved.Problem ?? "Choose a usable model for the bot.");
        }

        return new(selected.Connection.Id, selected.Connection.Name, selected.Model, selected.DisplayName, selected.Entry);
    }

    private async Task<string> DescribeModelForApproval(
        string fallbackLabel,
        string? modelQuery,
        string? connectionQuery,
        string? preferredModel,
        CancellationToken cancellationToken)
    {
        if (modelQuery is null && connectionQuery is null)
        {
            return fallbackLabel;
        }

        var snapshot = await models.ListUsableModels(cancellationToken);
        var resolved = CrewMatching.ResolveModel(snapshot, modelQuery, connectionQuery, preferredModel);
        return resolved.Selected is { } selected
            ? CrewMatching.FormatModel(selected)
            : (modelQuery ?? connectionQuery ?? fallbackLabel).Trim();
    }

    private async Task<PreparedTools> PrepareToolGrants(
        Bot caller,
        Bot parent,
        IReadOnlyList<string>? requested,
        CancellationToken cancellationToken)
    {
        if (requested is not { Count: > 0 })
        {
            return new([], false, false);
        }

        var loaded = await LoadToolCatalog(ensureBuiltins: true, cancellationToken);
        var callerCeilings = await tools.ListEffectiveGrants(caller.Id, cancellationToken);
        var parentCeilings = parent.Id == caller.Id ? callerCeilings : await tools.ListEffectiveGrants(parent.Id, cancellationToken);
        var grantableIds = GrantableIds(callerCeilings, parentCeilings);
        var resolved = CrewMatching.ResolveTools(requested, loaded.AllTools, loaded.ConnectionsById, loaded.McpModelNames, grantableIds);

        if (resolved.Problem is not null)
        {
            throw new BuiltinToolException(resolved.Problem);
        }

        List<WantedGrant> wanted = [];
        var needsSandbox = false;
        var needsDesktop = false;

        foreach (var tool in resolved.Tools)
        {
            var check = ValidateToolGrant(tool, caller, parent, callerCeilings, parentCeilings, loaded.ConnectionsById);

            if (check.Problem is not null)
            {
                throw new BuiltinToolException(check.Problem);
            }

            wanted.Add(new(tool.Id, check.Effect));

            if (SandboxTools.IsSandboxTool(tool.Name))
            {
                needsSandbox = true;
            }

            if (ComputerTools.IsComputerTool(tool.Name))
            {
                needsSandbox = true;
                needsDesktop = true;
            }
        }

        return new(wanted, needsSandbox, needsDesktop);
    }

    private async Task<string> DescribeToolsForApproval(
        Guid callerId,
        Guid parentId,
        IReadOnlyList<string> requested,
        SandboxPolicy currentSandboxPolicy,
        bool currentDesktop,
        CancellationToken cancellationToken)
    {
        var resolved = await ResolveToolsForApproval(callerId, parentId, requested, cancellationToken);

        if (resolved.Problem is not null || resolved.Tools.Count == 0)
        {
            return string.Join(", ", requested.Where(name => !string.IsNullOrWhiteSpace(name)).Select(name => name.Trim()));
        }

        var toolList = string.Join(", ", resolved.Tools.Select(tool => tool.Name));
        var addsDesktop = resolved.Tools.Any(tool => ComputerTools.IsComputerTool(tool.Name)) && !currentDesktop;
        var addsSandbox = !addsDesktop
            && resolved.Tools.Any(tool => SandboxTools.IsSandboxTool(tool.Name))
            && currentSandboxPolicy is SandboxPolicy.None;

        return addsDesktop
            ? $"{toolList} (enables desktop sandbox)"
            : addsSandbox
                ? $"{toolList} (enables sandbox)"
                : toolList;
    }


    private async Task<CrewToolsResolution> ResolveToolsForApproval(
        Guid callerId,
        Guid parentId,
        IReadOnlyList<string> requested,
        CancellationToken cancellationToken,
        bool includeMatchesOnError = false)
    {
        var loaded = await LoadToolCatalog(ensureBuiltins: false, cancellationToken);
        var callerCeilings = await tools.ListEffectiveGrants(callerId, cancellationToken);
        var parentCeilings = parentId == callerId
            ? callerCeilings
            : await tools.ListEffectiveGrants(parentId, cancellationToken);
        var grantableIds = GrantableIds(callerCeilings, parentCeilings);
        return CrewMatching.ResolveTools(
            requested,
            loaded.AllTools,
            loaded.ConnectionsById,
            loaded.McpModelNames,
            grantableIds,
            includeMatchesOnError);
    }

    private (GrantEffect? Effect, string? Problem) ValidateToolGrant(
        Tool tool,
        Bot caller,
        Bot parent,
        Dictionary<Guid, GrantEffect> callerCeilings,
        Dictionary<Guid, GrantEffect> parentCeilings,
        Dictionary<Guid, ToolConnection> connectionsById)
    {
        if (CrewTools.IsCrewTool(tool.Name))
        {
            return (null, $"Bots cannot grant the crew tool {tool.Name}. A person can grant it in the bot editor.");
        }

        if (FindToolPolicyProblem(tool, connectionsById) is { } policyProblem)
        {
            return (null, policyProblem);
        }

        if (!callerCeilings.TryGetValue(tool.Id, out var callerEffect) || callerEffect is GrantEffect.Deny)
        {
            return (null, $"{caller.Name} does not have the tool {tool.Name}, so it cannot grant it.");
        }

        var ceiling = callerEffect;

        if (parent.Id != caller.Id)
        {
            if (!parentCeilings.TryGetValue(tool.Id, out var parentEffect) || parentEffect is GrantEffect.Deny)
            {
                return (null, $"{parent.Name} does not have the tool {tool.Name}, so it cannot grant it.");
            }

            ceiling = GrantRules.Min(callerEffect, parentEffect);
        }

        var grantedEffect = catalog.AlwaysAsks(tool) && ceiling is GrantEffect.Allow ? GrantEffect.Ask : ceiling;
        return (grantedEffect, null);
    }

    private string? FindToolPolicyProblem(Tool tool, Dictionary<Guid, ToolConnection> connectionsById)
    {
        var rules = policies.Deployment;

        if (tool.SourceKind is ToolSourceKind.Builtin)
        {
            if (!builtins.Any(builtin => builtin.Name == tool.Name))
            {
                return $"The tool {tool.Name} is not available on this server.";
            }

            if (WebTools.IsWebTool(tool.Name) && !rules.AllowWebTools)
            {
                return $"This server does not offer {tool.Name} ({nameof(DeploymentPolicy.AllowWebTools)}).";
            }

            if (ImageTools.IsImageTool(tool.Name) && !rules.AllowImageGeneration)
            {
                return $"This server does not offer {tool.Name} ({nameof(DeploymentPolicy.AllowImageGeneration)}).";
            }

            return ComputerTools.IsComputerTool(tool.Name) ? FindDesktopPolicyProblem(tool.Name) : null;
        }

        if (!rules.AllowToolConnections)
        {
            return $"This server does not allow connected tools such as {tool.Name} ({nameof(DeploymentPolicy.AllowToolConnections)}).";
        }

        return tool.ToolConnectionId is { } connectionId
            && connectionsById.TryGetValue(connectionId, out var connection)
            && connection.Status is not ConnectionStatus.Disabled
                ? null
                : $"The connection for {tool.Name} is disabled or unavailable.";
    }

    private string? FindDesktopPolicyProblem(string toolName)
    {
        if (!policies.Deployment.AllowDesktopSandboxes)
        {
            return $"This server does not offer sandboxes with a screen for {toolName} ({nameof(DeploymentPolicy.AllowDesktopSandboxes)}).";
        }

        return sandboxAvailability.OffersDesktop
            ? null
            : $"This server has no sandboxes with a screen, so it cannot grant {toolName}.";
    }

    private bool IsGatedTool(Tool tool, GrantEffect effectiveCeiling, ToolConnection? connection) =>
        catalog.AlwaysAsks(tool)
        || effectiveCeiling is GrantEffect.Ask
        || ComputerTools.IsComputerTool(tool.Name)
        || SandboxTools.IsSandboxTool(tool.Name)
        || LocalTools.IsLocalTool(tool.Name)
        || LocalScreenTools.IsScreenTool(tool.Name)
        || LocalBrowser.IsBrowserTool(tool.Name)
        || (tool.ToolConnectionId is not null && tool.SensitivityOn(connection) is not ToolSensitivity.Read);

    private async Task<LoadedToolCatalog> LoadToolCatalog(bool ensureBuiltins, CancellationToken cancellationToken)
    {
        var builtinRows = ensureBuiltins
            ? await catalog.EnsureBuiltins(cancellationToken)
            : await tools.ListBuiltinTools(cancellationToken);
        var connectionRows = await tools.ListConnectionTools(cancellationToken);
        List<Tool> allTools = [.. builtinRows.Where(tool => !LocalScreenTools.IsPilot(tool)), .. connectionRows];
        var connectionsById = (await toolConnections.ListConnections(cancellationToken)).ToDictionary(connection => connection.Id);
        List<Guid> connectionIds = [.. connectionRows.Select(tool => tool.ToolConnectionId).OfType<Guid>().Distinct()];
        Dictionary<Guid, string> mcpModelNames = [];

        if (connectionIds.Count > 0)
        {
            var listedNames = await toolConnections.ListToolNames(connectionIds, cancellationToken);

            foreach (var group in listedNames.GroupBy(tool => tool.ToolConnectionId))
            {
                if (!connectionsById.TryGetValue(group.Key, out var connection))
                {
                    continue;
                }

                foreach (var (toolId, name) in ToolNames.ForConnection(connection.Slug, [.. group]))
                {
                    mcpModelNames[toolId] = name;
                }
            }
        }

        return new(allTools, connectionsById, mcpModelNames);
    }

    private static HashSet<Guid> GrantableIds(
        Dictionary<Guid, GrantEffect> callerCeilings,
        Dictionary<Guid, GrantEffect> parentCeilings) =>
    [
        .. callerCeilings
            .Where(pair => pair.Value is GrantEffect.Allow or GrantEffect.Ask
                && parentCeilings.TryGetValue(pair.Key, out var parentEffect)
                && parentEffect is GrantEffect.Allow or GrantEffect.Ask)
            .Select(pair => pair.Key),
    ];

    private static ScreenReader? ScreenReaderFor(ModelCatalogEntry? modelEntry, Bot parent, Bot caller) =>
        modelEntry?.EffectiveCapabilities.Vision is true
            ? null
            : parent.SandboxSettings.ScreenReader ?? caller.SandboxSettings.ScreenReader;

    private async Task<IReadOnlyList<string>> ListActiveOwnToolNames(
        Guid botId,
        IReadOnlyList<BotToolView>? updated,
        CancellationToken cancellationToken)
    {
        var own = await tools.ListOwnGrants(botId, cancellationToken);
        Dictionary<Guid, GrantEffect?> effects = [];

        foreach (var grant in own)
        {
            effects[grant.ToolId] = grant.Effect;
        }

        if (updated is not null)
        {
            foreach (var view in updated)
            {
                effects[view.Tool.Id] = view.Own;
            }
        }

        List<Guid> activeIds = [.. effects.Where(pair => pair.Value is GrantEffect.Allow or GrantEffect.Ask).Select(pair => pair.Key)];

        if (activeIds.Count == 0)
        {
            return [];
        }

        var names = await tools.ListToolNames(activeIds, cancellationToken);
        return [.. activeIds.Select(id => names.GetValueOrDefault(id)).OfType<string>().OrderBy(name => name, StringComparer.Ordinal)];
    }

    #endregion

    #region Authority

    /// <summary>
    /// The calling bot and who it acts as, once the server, the run's person, and the bot itself allow it to manage
    /// bots. Reading the bots beneath it needs a member; changing them needs a person who may change bots through
    /// the API, an owner or admin, because a bot never has more authority than the person its run is for.
    /// </summary>
    private async Task<(Bot Caller, AuditActor Actor)> CheckCaller(Guid botId, bool changesBots, CancellationToken cancellationToken)
    {
        if (!policies.Deployment.AllowBotsBuildingBots)
        {
            throw new BuiltinToolException(
                $"This server does not let bots make or manage bots ({nameof(DeploymentPolicy.AllowBotsBuildingBots)}). A person can do it in the bot editor.");
        }

        if (tenant is not { SpaceId: { } spaceId, UserId: { } userId }
            || await accounts.FindRole(spaceId, userId, cancellationToken) is not { } role)
        {
            throw new BuiltinToolException("The person this bot is working for is not a member of this space.");
        }

        if (changesBots && role is not (MembershipRole.Owner or MembershipRole.Admin))
        {
            throw new BuiltinToolException(
                "Only an owner or admin of this space can make or change bots, and the person this bot is working for is neither, so it cannot do it for them.");
        }

        if (await bots.FindBot(botId, cancellationToken) is not { Status: BotStatus.Active } caller)
        {
            throw new BuiltinToolException("This bot is paused or removed, so it cannot manage bots.");
        }

        return (caller, AuditActor.BotFor(botId, userId));
    }

    private async Task RequireBeneath(Guid botId, Guid targetId, CancellationToken cancellationToken)
    {
        if (targetId == botId)
        {
            throw new BuiltinToolException("A bot cannot change itself with the crew tools, only the bots beneath it. A person changes this bot in the bot editor.");
        }

        if (!await bots.IsBeneath(targetId, botId, cancellationToken))
        {
            throw new BuiltinToolException(NotBeneath(targetId));
        }
    }

    private static string NotBeneath(Guid targetId) =>
        $"There is no bot with the id {targetId} beneath this bot. A bot can manage only the bots beneath it; crew_list shows them.";

    private static Bot Accepted(BotChange change, Guid targetId) =>
        change.Bot ?? throw new BuiltinToolException(change.Problem ?? NotBeneath(targetId));

    /// <summary>The bot's whole definition with the parts the call names changed, so the person path checks every part.</summary>
    private static BotEdit EditOf(
        BotView current,
        CrewChange change,
        ResolvedModel resolvedModel,
        Bot parent,
        Bot caller,
        bool enableSandbox,
        bool enableDesktop)
    {
        var request = new UpdateBotRequest(
            change.Name,
            null,
            null,
            change.Description,
            change.Instructions,
            resolvedModel.ConnectionId,
            resolvedModel.Model,
            null,
            null,
            null,
            null,
            null,
            null);
        var edit = request.ToEdit(current);

        if (enableSandbox)
        {
            edit = edit with { SandboxPolicy = SandboxPolicy.Private };
        }

        if (enableDesktop)
        {
            var currentSettings = edit.SandboxSettings ?? new();
            edit = edit with
            {
                SandboxSettings = currentSettings with
                {
                    Desktop = true,
                    ScreenReader = currentSettings.ScreenReader ?? ScreenReaderFor(resolvedModel.Entry, parent, caller),
                },
            };
        }

        return edit;
    }

    #endregion

    #region Nested Types

    private sealed record ResolvedModel(
        Guid ConnectionId,
        string ConnectionName,
        string Model,
        string DisplayName,
        ModelCatalogEntry? Entry);

    private sealed record PreparedTools(
        IReadOnlyList<WantedGrant> Grants,
        bool NeedsSandbox,
        bool NeedsDesktop);

    private sealed record LoadedToolCatalog(
        IReadOnlyList<Tool> AllTools,
        Dictionary<Guid, ToolConnection> ConnectionsById,
        Dictionary<Guid, string> McpModelNames);

    #endregion
}
