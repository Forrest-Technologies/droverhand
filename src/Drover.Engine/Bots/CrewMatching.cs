namespace Drover.Engine.Bots;

/// <summary>Result of resolving a model and connection for a crew tool call.</summary>
public sealed record CrewModelResolution(
    UsableModelCandidate? Selected,
    ModelConnection? UnusableConnection,
    string? Problem);

/// <summary>Result of resolving requested tool or capability names for a crew tool call.</summary>
public sealed record CrewToolsResolution(
    IReadOnlyList<Tool> Tools,
    string? Problem);


/// <summary>
/// Forgiving matching for model names, connections, tool names, and capability groups used by the crew tools.
/// Produces plain-worded errors with closest matches when a request is unknown or ambiguous.
/// </summary>
public static class CrewMatching
{
    #region Private Fields

    private const int MaxSuggestions = 5;

    private static readonly (string[] Aliases, string Label, IReadOnlyList<string> ToolNames)[] capabilityGroups =
    [
        (["web", "web tools", "web access", "browsing"], "web tools", WebTools.Names),
        (["web search", "search"], "web search", [WebTools.SearchName]),
        (["page fetch", "web fetch", "fetch", "fetch page", "read page", "read web page"], "page fetch", [WebTools.FetchName]),
        (["sandbox", "shell", "terminal", "bash", "code", "code execution", "sandbox files"], "sandbox tools", SandboxTools.Names),
        (["computer", "computer use", "desktop", "desktop sandbox", "browser", "screen", "gui"], "computer use tools", ComputerTools.Names),
        (["image", "images", "image generation", "image create", "generate image"], "image generation", [ImageTools.CreateName]),
        (["memory", "notes"], "memory tools", MemoryTools.Names),
        (["routines", "routine", "schedules", "schedule"], "routine tools", ["routine.list", "routine.manage_own", "routine.manage_descendant"]),
        (["rules", "rule"], "rule tools", ["rule.list", "rule.manage_own", "rule.add_for_descendant", "rule.change_for_descendant"]),
        (["delegate", "delegation"], "delegation", [DelegateTool.Name]),
        (["bot messaging", "message bot", "messaging"], "bot messaging", [DelegateTool.MessageBotName]),
        (["clock", "time"], "clock", ["time.now"]),
        (["cards", "conversation cards"], "conversation cards", [ConversationCards.ShowName]),
        (["crew", "crew tools"], "crew tools", CrewTools.Names),
    ];

    #endregion

    #region Public Methods

    /// <summary>
    /// Resolves a requested model and optional connection against the space's usable connections and offered chat
    /// models. Returns a clear problem naming closest available models when unknown or ambiguous.
    /// </summary>
    public static CrewModelResolution ResolveModel(
        UsableModelsSnapshot snapshot,
        string? modelQuery,
        string? connectionQuery,
        string? preferredModel = null)
    {
        var candidates = snapshot.Models;
        ModelConnection? chosenConnection = null;

        if (!string.IsNullOrWhiteSpace(connectionQuery))
        {
            var matched = MatchConnection(snapshot.UsableConnections, connectionQuery);

            if (matched.Count == 0)
            {
                var unusable = MatchConnection(snapshot.AllConnections, connectionQuery);

                if (unusable.Count == 1)
                {
                    return new(null, unusable[0], null);
                }

                return new(null, null, UnknownConnectionMessage(connectionQuery.Trim(), snapshot.UsableConnections));
            }

            if (matched.Count > 1)
            {
                var names = string.Join(", ", matched.Take(MaxSuggestions).Select(connection => connection.Name));
                return new(null, null, $"More than one usable model connection matches \"{connectionQuery.Trim()}\": {names}. Name a more specific connection.");
            }

            chosenConnection = matched[0];
            candidates = [.. candidates.Where(candidate => candidate.Connection.Id == chosenConnection.Id)];
        }

        if (string.IsNullOrWhiteSpace(modelQuery))
        {
            return ResolveConnectionDefault(chosenConnection, candidates, preferredModel);
        }

        var query = modelQuery.Trim();

        if (candidates.Count == 0)
        {
            return new(
                null,
                null,
                chosenConnection is null
                    ? "No usable models are available in this space."
                    : $"The model connection {chosenConnection.Name} has no usable chat models available.");
        }

        var matches = MatchModels(candidates, query);

        if (matches.Count == 1)
        {
            return new(matches[0], null, null);
        }

        if (matches.Count > 1)
        {
            var listed = string.Join(", ", matches.Take(MaxSuggestions).Select(FormatModel));
            return new(null, null, $"More than one usable model matches \"{query}\": {listed}. Name a more specific model or pass connection.");
        }

        var closest = ClosestModels(candidates, query);
        var suggestions = string.Join(", ", closest.Select(FormatModel));
        return new(null, null, $"No usable model matches \"{query}\". Closest available models: {suggestions}.");
    }

    /// <summary>Formats a resolved model and its connection name for tool results and error messages.</summary>
    public static string FormatModel(UsableModelCandidate candidate) =>
        FormatModel(candidate.Model, candidate.DisplayName, candidate.Connection.Name);

    /// <summary>Formats a model id, display name, and connection name cleanly without repeating identical text.</summary>
    public static string FormatModel(string model, string? displayName, string connectionName) =>
        string.IsNullOrWhiteSpace(displayName) || string.Equals(displayName, model, StringComparison.OrdinalIgnoreCase)
            ? $"{model} ({connectionName})"
            : $"{displayName} ({model}, {connectionName})";

    /// <summary>
    /// Resolves requested tool names or capability group names against the space's catalog. Returns a plain-worded
    /// problem naming closest available tools if any requested entry is unknown or ambiguous. When
    /// <paramref name="includeMatchesOnError"/> is set, returns the valid matches alongside the first problem.
    /// </summary>
    public static CrewToolsResolution ResolveTools(
        IReadOnlyList<string> requested,
        IReadOnlyList<Tool> allTools,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById,
        IReadOnlyDictionary<Guid, string> mcpModelNames,
        IReadOnlySet<Guid> grantableToolIds,
        bool includeMatchesOnError = false)
    {
        List<Tool> available =
        [
            .. allTools.Where(tool => tool.State is AvailabilityState.Available
                && (tool.ToolConnectionId is null
                    || (connectionsById.TryGetValue(tool.ToolConnectionId.Value, out var connection)
                        && connection.Status is not ConnectionStatus.Disabled))),
        ];

        List<Tool> resolved = [];
        HashSet<Guid> seen = [];
        var firstProblem = (string?)null;

        foreach (var raw in requested)
        {
            var query = raw.Trim();

            if (query.Length == 0)
            {
                continue;
            }

            var (matched, problem) = MatchToolQuery(query, available, connectionsById, mcpModelNames, grantableToolIds);

            if (problem is not null)
            {
                if (!includeMatchesOnError)
                {
                    return new([], problem);
                }

                firstProblem ??= problem;
                continue;
            }

            foreach (var tool in matched)
            {
                if (seen.Add(tool.Id))
                {
                    resolved.Add(tool);
                }
            }
        }

        return new(resolved, firstProblem);
    }

    #endregion

    #region Model Matching

    private static CrewModelResolution ResolveConnectionDefault(
        ModelConnection? connection,
        IReadOnlyList<UsableModelCandidate> candidates,
        string? preferredModel)
    {
        if (connection is null)
        {
            return new(null, null, "Choose a model or model connection.");
        }

        if (candidates.Count == 0)
        {
            return new(null, null, $"The model connection {connection.Name} has no usable chat models available.");
        }

        if (!string.IsNullOrWhiteSpace(preferredModel)
            && candidates.FirstOrDefault(candidate => string.Equals(candidate.Model, preferredModel, StringComparison.OrdinalIgnoreCase)) is { } kept)
        {
            return new(kept, null, null);
        }

        if (!string.IsNullOrWhiteSpace(connection.DefaultModel)
            && candidates.FirstOrDefault(candidate => string.Equals(candidate.Model, connection.DefaultModel, StringComparison.OrdinalIgnoreCase)) is { } fallback)
        {
            return new(fallback, null, null);
        }

        if (candidates.Count == 1)
        {
            return new(candidates[0], null, null);
        }

        var available = string.Join(", ", candidates.Take(MaxSuggestions).Select(FormatModel));
        return new(null, null, $"Pass model for {connection.Name}. Available models: {available}.");
    }

    private static List<ModelConnection> MatchConnection(IReadOnlyList<ModelConnection> connections, string query)
    {
        var trimmed = query.Trim();

        if (Guid.TryParse(trimmed, out var id))
        {
            return [.. connections.Where(connection => connection.Id == id)];
        }

        List<ModelConnection> exact =
        [
            .. connections.Where(connection =>
                string.Equals(connection.Name, trimmed, StringComparison.OrdinalIgnoreCase)
                || string.Equals(connection.Kind, trimmed, StringComparison.OrdinalIgnoreCase)),
        ];

        if (exact.Count > 0)
        {
            return exact;
        }

        var normalized = Normalize(trimmed);
        var compact = Compact(trimmed);

        List<ModelConnection> normalizedExact =
        [
            .. connections.Where(connection =>
                Normalize(connection.Name) == normalized
                || Normalize(connection.Kind) == normalized
                || (compact.Length > 0 && (Compact(connection.Name) == compact || Compact(connection.Kind) == compact))),
        ];

        if (normalizedExact.Count > 0)
        {
            return normalizedExact;
        }

        var tokens = Tokens(normalized);
        return
        [
            .. connections.Where(connection =>
                MatchesPartial(Normalize(connection.Name), Compact(connection.Name), tokens, compact)
                || MatchesPartial(Normalize(connection.Kind), Compact(connection.Kind), tokens, compact)),
        ];
    }

    private static string UnknownConnectionMessage(string query, IReadOnlyList<ModelConnection> usable)
    {
        if (usable.Count == 0)
        {
            return $"No usable model connection matches \"{query}\". No usable model connections are configured in this space.";
        }

        var closest = usable
            .OrderBy(connection => Distance(query, connection.Name))
            .ThenBy(connection => connection.Name, StringComparer.OrdinalIgnoreCase)
            .Take(MaxSuggestions)
            .Select(connection => connection.Name);
        return $"No usable model connection matches \"{query}\". Usable connections: {string.Join(", ", closest)}.";
    }

    private static List<UsableModelCandidate> MatchModels(IReadOnlyList<UsableModelCandidate> candidates, string query)
    {
        List<UsableModelCandidate> exact =
        [
            .. candidates.Where(candidate =>
                string.Equals(candidate.Model, query, StringComparison.OrdinalIgnoreCase)
                || string.Equals(candidate.DisplayName, query, StringComparison.OrdinalIgnoreCase)),
        ];

        if (exact.Count > 0)
        {
            return exact;
        }

        var normalized = Normalize(query);
        var compact = Compact(query);

        List<UsableModelCandidate> normalizedExact =
        [
            .. candidates.Where(candidate =>
                Normalize(candidate.Model) == normalized
                || Normalize(ModelSuffix(candidate.Model)) == normalized
                || Normalize(candidate.DisplayName) == normalized
                || (compact.Length > 0
                    && (Compact(candidate.Model) == compact
                        || Compact(ModelSuffix(candidate.Model)) == compact
                        || Compact(candidate.DisplayName) == compact))),
        ];

        if (normalizedExact.Count > 0)
        {
            return normalizedExact;
        }

        var tokens = Tokens(normalized);

        if (tokens.Length == 0 && compact.Length < 2)
        {
            return [];
        }

        return
        [
            .. candidates.Where(candidate =>
                MatchesPartial(Normalize(candidate.Model), Compact(candidate.Model), tokens, compact)
                || MatchesPartial(Normalize(candidate.DisplayName), Compact(candidate.DisplayName), tokens, compact)),
        ];
    }

    private static List<UsableModelCandidate> ClosestModels(IReadOnlyList<UsableModelCandidate> candidates, string query) =>
    [
        .. candidates
            .OrderBy(candidate => Math.Min(Distance(query, candidate.Model), Distance(query, candidate.DisplayName)))
            .ThenBy(candidate => candidate.DisplayName, StringComparer.OrdinalIgnoreCase)
            .ThenBy(candidate => candidate.Connection.Name, StringComparer.OrdinalIgnoreCase)
            .Take(MaxSuggestions),
    ];

    private static string ModelSuffix(string model)
    {
        var slash = model.LastIndexOf('/');
        return slash >= 0 && slash < model.Length - 1 ? model[(slash + 1)..] : model;
    }

    #endregion

    #region Tool Matching

    private static (List<Tool> Matched, string? Problem) MatchToolQuery(
        string query,
        IReadOnlyList<Tool> available,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById,
        IReadOnlyDictionary<Guid, string> mcpModelNames,
        IReadOnlySet<Guid> grantableToolIds)
    {
        var exact = MatchExactTool(query, available, connectionsById, mcpModelNames);

        if (exact.Count == 1)
        {
            return (exact, null);
        }

        if (exact.Count > 1)
        {
            return ([], AmbiguousToolMessage(query, exact, connectionsById));
        }

        var normalized = Normalize(query);

        if (FindCapabilityGroup(normalized) is { } group)
        {
            List<Tool> groupTools =
            [
                .. available.Where(tool => tool.SourceKind is ToolSourceKind.Builtin
                    && group.ToolNames.Contains(tool.Name, StringComparer.Ordinal)),
            ];

            if (groupTools.Count > 0)
            {
                return (groupTools, null);
            }

            return ([], UnavailableCapabilityMessage(group.Label, available, connectionsById, grantableToolIds));
        }

        var byTitle = MatchToolByTitleOrNormalizedName(normalized, Compact(query), available, connectionsById, mcpModelNames);

        if (byTitle.Count == 1)
        {
            return (byTitle, null);
        }

        if (byTitle.Count > 1)
        {
            return ([], AmbiguousToolMessage(query, byTitle, connectionsById));
        }

        var byConnection = MatchToolConnectionGroup(normalized, Compact(query), available, connectionsById);

        if (byConnection.Count > 0)
        {
            return (byConnection, null);
        }

        var partial = MatchToolPartial(normalized, Compact(query), available, connectionsById, mcpModelNames);

        if (partial.Count == 1)
        {
            return (partial, null);
        }

        if (partial.Count > 1)
        {
            return ([], AmbiguousToolMessage(query, partial, connectionsById));
        }

        return ([], UnknownToolMessage(query, available, connectionsById, grantableToolIds));
    }

    private static List<Tool> MatchExactTool(
        string query,
        IReadOnlyList<Tool> available,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById,
        IReadOnlyDictionary<Guid, string> mcpModelNames) =>
    [
        .. available.Where(tool =>
            string.Equals(tool.Name, query, StringComparison.OrdinalIgnoreCase)
            || (tool.SourceKind is ToolSourceKind.Builtin
                && string.Equals(BuiltinTool.ModelName(tool.Name), query, StringComparison.OrdinalIgnoreCase))
            || (mcpModelNames.TryGetValue(tool.Id, out var modelName)
                && string.Equals(modelName, query, StringComparison.OrdinalIgnoreCase))
            || MatchesQualifiedConnectionTool(query, tool, connectionsById)),
    ];

    private static bool MatchesQualifiedConnectionTool(
        string query,
        Tool tool,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById)
    {
        if (tool.ToolConnectionId is not { } connectionId || !connectionsById.TryGetValue(connectionId, out var connection))
        {
            return false;
        }

        return string.Equals(query, $"{connection.Slug}.{tool.Name}", StringComparison.OrdinalIgnoreCase)
            || string.Equals(query, $"{connection.Slug}/{tool.Name}", StringComparison.OrdinalIgnoreCase)
            || string.Equals(query, $"{connection.Slug}:{tool.Name}", StringComparison.OrdinalIgnoreCase)
            || string.Equals(query, $"{connection.Name}.{tool.Name}", StringComparison.OrdinalIgnoreCase)
            || string.Equals(query, $"{connection.Name}/{tool.Name}", StringComparison.OrdinalIgnoreCase)
            || string.Equals(query, $"{connection.Name}:{tool.Name}", StringComparison.OrdinalIgnoreCase);
    }

    private static (string[] Aliases, string Label, IReadOnlyList<string> ToolNames)? FindCapabilityGroup(string normalized)
    {
        foreach (var group in capabilityGroups)
        {
            if (group.Aliases.Contains(normalized, StringComparer.Ordinal))
            {
                return group;
            }
        }

        return null;
    }

    private static List<Tool> MatchToolByTitleOrNormalizedName(
        string normalized,
        string compact,
        IReadOnlyList<Tool> available,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById,
        IReadOnlyDictionary<Guid, string> mcpModelNames) =>
    [
        .. available.Where(tool =>
            Normalize(tool.Name) == normalized
            || (!string.IsNullOrWhiteSpace(tool.Title) && Normalize(tool.Title) == normalized)
            || (mcpModelNames.TryGetValue(tool.Id, out var modelName) && Normalize(modelName) == normalized)
            || (compact.Length > 0
                && (Compact(tool.Name) == compact
                    || (!string.IsNullOrWhiteSpace(tool.Title) && Compact(tool.Title) == compact)
                    || (tool.ToolConnectionId is { } connectionId
                        && connectionsById.TryGetValue(connectionId, out var connection)
                        && (Compact($"{connection.Name} {tool.Name}") == compact || Compact($"{connection.Slug} {tool.Name}") == compact))))),
    ];

    private static List<Tool> MatchToolConnectionGroup(
        string normalized,
        string compact,
        IReadOnlyList<Tool> available,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById)
    {
        List<ToolConnection> matchedConnections =
        [
            .. connectionsById.Values
                .Where(connection => connection.Status is not ConnectionStatus.Disabled
                    && (Normalize(connection.Name) == normalized
                        || Normalize(connection.Slug) == normalized
                        || (compact.Length > 0 && (Compact(connection.Name) == compact || Compact(connection.Slug) == compact)))),
        ];

        if (matchedConnections.Count != 1)
        {
            return [];
        }

        var connectionId = matchedConnections[0].Id;
        return [.. available.Where(tool => tool.ToolConnectionId == connectionId)];
    }

    private static List<Tool> MatchToolPartial(
        string normalized,
        string compact,
        IReadOnlyList<Tool> available,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById,
        IReadOnlyDictionary<Guid, string> mcpModelNames)
    {
        var tokens = Tokens(normalized);

        if (tokens.Length == 0 && compact.Length < 2)
        {
            return [];
        }

        return
        [
            .. available
                .Where(tool => !CrewTools.IsCrewTool(tool.Name))
                .Where(tool =>
                    MatchesPartial(Normalize(tool.Name), Compact(tool.Name), tokens, compact)
                    || (!string.IsNullOrWhiteSpace(tool.Title) && MatchesPartial(Normalize(tool.Title), Compact(tool.Title), tokens, compact))
                    || (mcpModelNames.TryGetValue(tool.Id, out var modelName) && MatchesPartial(Normalize(modelName), Compact(modelName), tokens, compact))
                    || (tool.ToolConnectionId is { } connectionId
                        && connectionsById.TryGetValue(connectionId, out var connection)
                        && MatchesPartial(Normalize($"{connection.Name} {tool.Name}"), Compact($"{connection.Name} {tool.Name}"), tokens, compact))),
        ];
    }

    private static string AmbiguousToolMessage(string query, IReadOnlyList<Tool> matches, IReadOnlyDictionary<Guid, ToolConnection> connectionsById)
    {
        var listed = string.Join(", ", matches.Take(MaxSuggestions).Select(tool => FormatTool(tool, connectionsById)));
        return $"More than one tool matches \"{query}\": {listed}. Name a more specific tool.";
    }

    private static string UnavailableCapabilityMessage(
        string label,
        IReadOnlyList<Tool> available,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById,
        IReadOnlySet<Guid> grantableToolIds)
    {
        var pool = SuggestionPool(available, grantableToolIds);

        if (pool.Count == 0)
        {
            return $"This server does not have {label}.";
        }

        var listed = string.Join(", ", pool.OrderBy(tool => tool.Name, StringComparer.Ordinal).Take(MaxSuggestions).Select(tool => FormatTool(tool, connectionsById)));
        return $"This server does not have {label}. Available tools: {listed}.";
    }

    private static string UnknownToolMessage(
        string query,
        IReadOnlyList<Tool> available,
        IReadOnlyDictionary<Guid, ToolConnection> connectionsById,
        IReadOnlySet<Guid> grantableToolIds)
    {
        var pool = SuggestionPool(available, grantableToolIds);

        if (pool.Count == 0)
        {
            return $"No tool matches \"{query}\". No grantable tools are available.";
        }

        var closest = pool
            .OrderBy(tool => ToolDistance(query, tool))
            .ThenBy(tool => tool.Name, StringComparer.Ordinal)
            .Take(MaxSuggestions)
            .Select(tool => FormatTool(tool, connectionsById));
        return $"No tool matches \"{query}\". Closest available tools: {string.Join(", ", closest)}.";
    }

    private static List<Tool> SuggestionPool(IReadOnlyList<Tool> available, IReadOnlySet<Guid> grantableToolIds)
    {
        List<Tool> grantable = [.. available.Where(tool => !CrewTools.IsCrewTool(tool.Name) && grantableToolIds.Contains(tool.Id))];

        if (grantable.Count > 0)
        {
            return grantable;
        }

        return [.. available.Where(tool => !CrewTools.IsCrewTool(tool.Name))];
    }

    private static int ToolDistance(string query, Tool tool)
    {
        var nameDistance = Distance(query, tool.Name);
        return string.IsNullOrWhiteSpace(tool.Title) ? nameDistance : Math.Min(nameDistance, Distance(query, tool.Title));
    }

    private static string FormatTool(Tool tool, IReadOnlyDictionary<Guid, ToolConnection> connectionsById)
    {
        if (tool.ToolConnectionId is { } connectionId && connectionsById.TryGetValue(connectionId, out var connection))
        {
            return $"{connection.Slug}.{tool.Name} ({connection.Name})";
        }

        return string.IsNullOrWhiteSpace(tool.Title) || string.Equals(tool.Title, tool.Name, StringComparison.OrdinalIgnoreCase)
            ? tool.Name
            : $"{tool.Name} ({tool.Title})";
    }

    #endregion

    #region Text Similarity

    private static string Normalize(string text)
    {
        var builder = new StringBuilder(text.Length);
        var lastSpace = true;

        foreach (var character in text)
        {
            if (char.IsLetterOrDigit(character))
            {
                builder.Append(char.ToLowerInvariant(character));
                lastSpace = false;
            }
            else if (!lastSpace)
            {
                builder.Append(' ');
                lastSpace = true;
            }
        }

        return builder.ToString().Trim();
    }

    private static string Compact(string text) =>
        new([.. text.Where(char.IsLetterOrDigit).Select(char.ToLowerInvariant)]);

    private static string[] Tokens(string normalized)
    {
        if (normalized.Length == 0)
        {
            return [];
        }

        return normalized.Split(' ', StringSplitOptions.RemoveEmptyEntries);
    }

    private static bool MatchesPartial(string candidateNormalized, string candidateCompact, string[] queryTokens, string queryCompact)
    {
        if (queryCompact.Length >= 2 && candidateCompact.Contains(queryCompact, StringComparison.Ordinal))
        {
            return true;
        }

        if (queryTokens.Length == 0)
        {
            return false;
        }

        var candidateTokens = Tokens(candidateNormalized);
        return queryTokens.All(token => candidateTokens.Any(candidate => candidate.Contains(token, StringComparison.Ordinal)));
    }

    private static int Distance(string query, string candidate)
    {
        var a = Normalize(query);
        var b = Normalize(candidate);

        if (a == b)
        {
            return 0;
        }

        var queryTokens = Tokens(a);
        var candidateTokens = Tokens(b);
        var shared = queryTokens.Count(token => candidateTokens.Any(part => part.Contains(token, StringComparison.Ordinal) || token.Contains(part, StringComparison.Ordinal)));
        var raw = Levenshtein(a, b);
        return Math.Max(0, raw - (shared * 3));
    }

    private static int Levenshtein(string source, string target)
    {
        if (source.Length == 0)
        {
            return target.Length;
        }

        if (target.Length == 0)
        {
            return source.Length;
        }

        var previous = new int[target.Length + 1];
        var current = new int[target.Length + 1];

        for (var j = 0; j <= target.Length; j++)
        {
            previous[j] = j;
        }

        for (var i = 1; i <= source.Length; i++)
        {
            current[0] = i;

            for (var j = 1; j <= target.Length; j++)
            {
                var cost = source[i - 1] == target[j - 1] ? 0 : 1;
                current[j] = Math.Min(
                    Math.Min(previous[j] + 1, current[j - 1] + 1),
                    previous[j - 1] + cost);
            }

            (previous, current) = (current, previous);
        }

        return previous[target.Length];
    }

    #endregion
}
