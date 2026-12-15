namespace Drover.Engine.Bots;

/// <summary>
/// One tool as a bot's editor shows it. Own is the bot's own setting, null when it holds no grant. The ceiling is the
/// most the editor may give: what its parent can do for built-ins, or allow for connected tools and top-level bots. A tool that always asks waits
/// for a person before every use, whatever the grant.
/// </summary>
public sealed record BotToolView(
    Tool Tool,
    ToolConnection? Connection,
    GrantEffect? Own,
    bool NeedsReview,
    GrantEffect? Ceiling,
    string? CeilingBotName,
    bool AlwaysAsks = false,
    string? Setup = null);

/// <summary>The result of setting a grant. With neither a tool nor a problem, there is no such bot or tool.</summary>
public sealed record GrantChange(BotToolView? Tool, string? Problem)
{
    public static GrantChange NotFound { get; } = new(null, null);
}

/// <summary>One tool's wanted setting. A null effect is off: the bot's grant is taken away.</summary>
public sealed record WantedGrant(Guid ToolId, GrantEffect? Effect);

/// <summary>The result of setting several grants at once. With neither tools nor a problem, there is no such bot or tool.</summary>
public sealed record GrantsChange(IReadOnlyList<BotToolView>? Tools, string? Problem)
{
    public static GrantsChange NotFound { get; } = new(null, null);
}

/// <summary>
/// What a space administrator sets a bot's tools to. Connected tools are granted directly to the edited bot.
/// Built-in tools still respect the parent's effective grant.
/// </summary>
public sealed class GrantService(
    BotRepository bots,
    ToolRepository tools,
    ToolConnectionRepository connections,
    ToolCatalog catalog,
    DecisionConnectionRepository decisions,
    IOptions<DeploymentPolicyOptions> deployment,
    AuditLog audit,
    ILogger<GrantService> logger)
{
    #region Public Methods

    /// <summary>Every tool of the space with this bot's setting for it, or null when there is no such bot.</summary>
    public async Task<IReadOnlyList<BotToolView>?> ListTools(Guid botId, CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is not { Status: not BotStatus.Removed } bot)
        {
            return null;
        }

        var parent = await FindParent(bot, cancellationToken);
        var ceilings = parent is null ? null : await tools.ListEffectiveGrants(parent.Id, cancellationToken);
        var own = (await tools.ListOwnGrants(botId, cancellationToken)).ToDictionary(grant => grant.ToolId);
        var byId = (await connections.ListConnections(cancellationToken)).ToDictionary(connection => connection.Id);
        var all = await ListAllTools(cancellationToken);
        var setup = await PilotSetup(all, cancellationToken);

        return [.. all.Select(tool => View(tool, byId, own.GetValueOrDefault(tool.Id), parent, ceilings) with
        {
            AlwaysAsks = catalog.AlwaysAsks(tool),
            Setup = IsPilot(tool) ? setup : null,
        })];
    }

    /// <summary>Sets one tool for one bot. A null effect is off: the bot's grant is taken away.</summary>
    public async Task<GrantChange> SetGrant(Guid botId, Guid toolId, GrantEffect? effect, Guid actorUserId, CancellationToken cancellationToken)
    {
        var change = await SetGrants(botId, [new(toolId, effect)], actorUserId, cancellationToken);
        return new GrantChange(change.Tools?.Single(), change.Problem);
    }

    /// <summary>
    /// Sets several tools for one bot together. Built-in changes are checked against the parent before any is made.
    /// A null effect is off.
    /// </summary>
    public async Task<GrantsChange> SetGrants(Guid botId, IReadOnlyList<WantedGrant> wanted, Guid actorUserId, CancellationToken cancellationToken)
    {
        if (await bots.GetBotForUpdate(botId, cancellationToken) is not { } bot)
        {
            return GrantsChange.NotFound;
        }

        var all = (await ListAllTools(cancellationToken)).ToDictionary(tool => tool.Id);

        if (wanted.Any(change => !all.ContainsKey(change.ToolId)))
        {
            return GrantsChange.NotFound;
        }

        var parent = await FindParent(bot, cancellationToken);
        var ceilings = parent is null ? null : await tools.ListEffectiveGrants(parent.Id, cancellationToken);

        if (parent is not null && FindCeilingProblem(wanted.Where(change => all[change.ToolId].ToolConnectionId is null), ceilings!, parent) is { } problem)
        {
            return new GrantsChange(null, problem);
        }

        var own = (await tools.ListOwnGrants(botId, cancellationToken)).ToDictionary(grant => grant.ToolId);
        var byId = (await connections.ListConnections(cancellationToken)).ToDictionary(connection => connection.Id);
        var setup = await PilotSetup(wanted.Select(change => all[change.ToolId]), cancellationToken);
        List<BotToolView> changed = [];

        foreach (var change in wanted)
        {
            var tool = all[change.ToolId];
            var stored = await Write(bot, tool, own.GetValueOrDefault(tool.Id), change.Effect, actorUserId, cancellationToken);
            changed.Add(View(tool, byId, stored, parent, ceilings) with
            {
                AlwaysAsks = catalog.AlwaysAsks(tool),
                Setup = IsPilot(tool) ? setup : null,
            });
        }

        return new GrantsChange(changed, null);
    }

    /// <summary>
    /// Sets several tools for a descendant bot on behalf of a calling bot. Every tool (built-in and connected) is
    /// checked against both the parent's and the calling bot's effective grants before any write, crew tools are
    /// refused, and bot-issued grants are never direct.
    /// </summary>
    public async Task<GrantsChange> SetBotGrants(Guid botId, IReadOnlyList<WantedGrant> wanted, AuditActor actor, CancellationToken cancellationToken)
    {
        if (await bots.GetBotForUpdate(botId, cancellationToken) is not { } bot)
        {
            return GrantsChange.NotFound;
        }

        var all = (await ListAllTools(cancellationToken)).ToDictionary(tool => tool.Id);

        if (wanted.Any(change => !all.ContainsKey(change.ToolId)))
        {
            return GrantsChange.NotFound;
        }

        var parent = await FindParent(bot, cancellationToken);

        if (parent is null)
        {
            return new GrantsChange(null, "A bot can only grant tools to bots beneath it.");
        }

        var parentCeilings = await tools.ListEffectiveGrants(parent.Id, cancellationToken);
        var caller = actor.BotId is { } callerId && callerId != parent.Id
            ? await bots.FindBot(callerId, cancellationToken)
            : parent;

        if (caller is null)
        {
            return new GrantsChange(null, "The calling bot no longer exists.");
        }

        var callerCeilings = caller.Id == parent.Id
            ? parentCeilings
            : await tools.ListEffectiveGrants(caller.Id, cancellationToken);

        foreach (var change in wanted)
        {
            if (change.Effect is not { } wantedEffect)
            {
                continue;
            }

            var tool = all[change.ToolId];

            if (CrewTools.IsCrewTool(tool.Name))
            {
                return new GrantsChange(null, $"Bots cannot grant the crew tool {tool.Name}. A person can grant it in the bot editor.");
            }

            if (FindCeilingProblem(wantedEffect, callerCeilings.TryGetValue(tool.Id, out var callerCeiling) ? callerCeiling : null, caller, tool.Name) is { } callerProblem)
            {
                return new GrantsChange(null, callerProblem);
            }

            if (caller.Id != parent.Id
                && FindCeilingProblem(wantedEffect, parentCeilings.TryGetValue(tool.Id, out var parentCeiling) ? parentCeiling : null, parent, tool.Name) is { } parentProblem)
            {
                return new GrantsChange(null, parentProblem);
            }
        }

        var own = (await tools.ListOwnGrants(botId, cancellationToken)).ToDictionary(grant => grant.ToolId);
        var byId = (await connections.ListConnections(cancellationToken)).ToDictionary(connection => connection.Id);
        var setup = await PilotSetup(wanted.Select(change => all[change.ToolId]), cancellationToken);
        List<BotToolView> changed = [];

        foreach (var change in wanted)
        {
            var tool = all[change.ToolId];
            var effect = change.Effect is { } wantedEffect && catalog.AlwaysAsks(tool) && wantedEffect is GrantEffect.Allow
                ? GrantEffect.Ask
                : change.Effect;
            var stored = await Write(bot, tool, own.GetValueOrDefault(tool.Id), effect, actor, allowDirect: false, cancellationToken);
            changed.Add(View(tool, byId, stored, parent, parentCeilings) with
            {
                AlwaysAsks = catalog.AlwaysAsks(tool),
                Setup = IsPilot(tool) ? setup : null,
            });
        }

        return new GrantsChange(changed, null);
    }

    /// <summary>A grant as the API and the audit log spell it. No grant, and an explicit deny, are both off.</summary>
    public static string Word(GrantEffect? effect) => effect switch
    {
        GrantEffect.Allow => "allow",
        GrantEffect.Ask => "ask",
        _ => "off",
    };

    /// <summary>
    /// A grant as the audit log keeps it: the stored effect and review state, so that a deny and no grant, which the
    /// editor both shows as off, are told apart. No grant is both values absent.
    /// </summary>
    public static JsonObject Snapshot(ToolGrant? grant) => new()
    {
        ["effect"] = grant is null ? null : Words.Of(grant.Effect),
        ["direct"] = grant?.IsDirect is true ? true : null,
        ["review_state"] = grant is null ? null : Words.Of(grant.ReviewState),
    };

    #endregion

    #region Private Methods

    /// <summary>
    /// A first grant on a tool whose changed definition nobody has accepted waits for that review like every other
    /// grant on it. Without this, taking a grant away and giving it back would be a way around the review.
    /// </summary>
    private async Task<ReviewState> ReviewStateForNewGrant(Tool tool, CancellationToken cancellationToken) =>
        tool.ReviewedDefinition is not null || (await connections.ListToolsNeedingReview([tool.Id], cancellationToken)).Count > 0
            ? ReviewState.NeedsReview
            : ReviewState.Current;

    // Writes one grant as it is wanted and records the change. Returns the grant as it now stands, null for off.
    private Task<ToolGrant?> Write(Bot bot, Tool tool, ToolGrant? stored, GrantEffect? effect, Guid actorUserId, CancellationToken cancellationToken) =>
        Write(bot, tool, stored, effect, AuditActor.Person(actorUserId), allowDirect: true, cancellationToken);

    private async Task<ToolGrant?> Write(
        Bot bot,
        Tool tool,
        ToolGrant? stored,
        GrantEffect? effect,
        AuditActor actor,
        bool allowDirect,
        CancellationToken cancellationToken)
    {
        var before = Snapshot(stored);
        var isDirect = allowDirect && bot.ParentBotId is not null && tool.ToolConnectionId is not null;

        if (effect is null && stored is not null)
        {
            tools.Remove(stored);
            stored = null;
        }
        else if (effect is { } set && stored is null)
        {
            stored = new ToolGrant
            {
                BotId = bot.Id,
                ToolId = tool.Id,
                Effect = set,
                IsDirect = isDirect,
                ReviewState = await ReviewStateForNewGrant(tool, cancellationToken),
                GrantedByUserId = actor.UserId,
                GrantedByBotId = actor.BotId,
            };
            tools.Add(stored);
        }
        else if (effect is { } changed && stored is not null && (stored.Effect != changed || (allowDirect && stored.IsDirect != isDirect)))
        {
            // The review state is never touched here: choosing an effect is not reading a changed definition.
            // A bot changing an existing grant clears IsDirect so a bot-raised grant always narrows along the tree.
            stored.Effect = changed;
            stored.IsDirect = isDirect;
            stored.GrantedByUserId = actor.UserId;
            stored.GrantedByBotId = actor.BotId;
        }

        var about = new JsonObject { ["tool_id"] = tool.Id, ["tool"] = tool.Name };

        if (audit.Record(actor, "grant.changed", AuditTargets.Bot, bot.Id, before, Snapshot(stored), about))
        {
            logger.LogInformation("Bot {BotId} has tool {ToolId} set to {Grant}", bot.Id, tool.Id, Word(effect));
        }

        return stored;
    }

    // The first change that would give the bot more than its parent holds, said as the person is told it.
    private static string? FindCeilingProblem(IEnumerable<WantedGrant> wanted, Dictionary<Guid, GrantEffect> ceilings, Bot parent) =>
        wanted
            .Where(change => change.Effect is not null)
            .Select(change => FindCeilingProblem(change.Effect!.Value, ceilings.TryGetValue(change.ToolId, out var ceiling) ? ceiling : null, parent))
            .FirstOrDefault(problem => problem is not null);

    private static string? FindCeilingProblem(GrantEffect wanted, GrantEffect? ceiling, Bot parent, string? toolName = null)
    {
        var subject = toolName is null ? "this tool" : $"the tool {toolName}";

        if (ceiling is null or GrantEffect.Deny)
        {
            return $"{parent.Name} does not have {subject}. Give it to {parent.Name} first.";
        }

        return wanted > ceiling
            ? $"{parent.Name} has {subject} set to ask. Raise it on {parent.Name} first."
            : null;
    }

    private static bool IsPilot(Tool tool) =>
        tool is { SourceKind: ToolSourceKind.Builtin, Name: LocalScreenTools.PilotName };

    /// <summary>
    /// What the fast lane of the screen tools still needs before any bot can use it, read only when it is among the
    /// tools shown: a server that offers it, and a decision model the space connected and that passed its last test.
    /// </summary>
    private async Task<string?> PilotSetup(IEnumerable<Tool> shown, CancellationToken cancellationToken)
    {
        var rules = deployment.Value.Rules;

        if (!shown.Any(IsPilot))
        {
            return null;
        }

        if (!rules.AllowScreenPilot)
        {
            return ToolSetup.ServerOff;
        }

        return LocalPilot.Ready(rules, await decisions.FindConnection(cancellationToken)) ? null : ToolSetup.DecisionModel;
    }

    private static BotToolView View(
        Tool tool,
        Dictionary<Guid, ToolConnection> connections,
        ToolGrant? own,
        Bot? parent,
        Dictionary<Guid, GrantEffect>? ceilings) =>
        new(
            tool,
            tool.ToolConnectionId is { } connectionId ? connections.GetValueOrDefault(connectionId) : null,
            own?.Effect,
            own?.ReviewState is ReviewState.NeedsReview,
            ceilings is null || tool.ToolConnectionId is not null
                ? GrantEffect.Allow
                : ceilings.TryGetValue(tool.Id, out var ceiling) ? ceiling : null,
            tool.ToolConnectionId is null ? parent?.Name : null);

    private async Task<Bot?> FindParent(Bot bot, CancellationToken cancellationToken) =>
        bot.ParentBotId is { } parentId ? await bots.FindBot(parentId, cancellationToken) : null;

    /// <summary>Built-in tools first, then the tools of connections. Built-ins a space lacks are added on the way.</summary>
    private async Task<List<Tool>> ListAllTools(CancellationToken cancellationToken) =>
        [
            .. (await catalog.EnsureBuiltins(cancellationToken)).OrderBy(tool => tool.Name, StringComparer.Ordinal),
            .. await tools.ListConnectionTools(cancellationToken),
        ];

    #endregion
}
