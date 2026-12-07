namespace Drover.Engine.Threads;

/// <summary>A model and the connection through which a conversation answers.</summary>
public sealed record ConversationModelSelection(Guid ConnectionId, string Model);

/// <summary>
/// An allowed model, the connection name shown to the person choosing it, and what a person calls the connection's
/// kind of provider.
/// </summary>
public sealed record ConversationModelCandidate(ModelCatalogEntry Entry, string Provider, string? KindName = null);

/// <summary>A connection the run's person cannot use, why, and whether signing in would fix it.</summary>
public sealed record UnavailableConnection(ModelConnection Connection, string KindName, string Problem, bool NeedsSignIn)
{
    #region Public Methods

    /// <summary>The connection as a client reads it: the one action is signing in when that is what is missing, else managing.</summary>
    public UnavailableModelConnection ToResponse() =>
        new(Connection.Id, Connection.Name, KindName, Problem, NeedsSignIn ? "sign-in" : "manage");

    #endregion
}

/// <summary>An offered chat model on a connection usable by the run's person, with its connection details.</summary>
public sealed record UsableModelCandidate(ModelConnection Connection, string Model, string DisplayName, ModelCatalogEntry? Entry = null);

/// <summary>The space's connections, those usable by the run's person, and their offered chat models.</summary>
public sealed record UsableModelsSnapshot(
    IReadOnlyList<ModelConnection> AllConnections,
    IReadOnlyList<ModelConnection> UsableConnections,
    IReadOnlyList<UsableModelCandidate> Models);

/// <summary>
/// The models a conversation with a bot may answer with in place of the bot's own. An older caller stays on the bot's
/// connection. A caller that opts in may choose an offered model on any connection in the space. Limits only narrow.
/// </summary>
public sealed class ConversationModels(
    ModelConnectionRepository connections,
    ModelConnectionCredentialRepository signIns,
    ModelFavoriteRepository favorites,
    ModelCredentials credentials,
    ModelProviderCatalog providers,
    PolicyService policies,
    TenantContext tenant)
{
    #region Public Methods

    /// <summary>The models the bot's conversations may choose on its own connection, by name.</summary>
    public async Task<List<ModelCatalogEntry>> ListAllowed(Bot bot, CancellationToken cancellationToken)
    {
        var catalog = await connections.ListCatalog(bot.ModelConnectionId, cancellationToken);
        var budget = await Budget(bot, cancellationToken);
        return [.. catalog.Where(entry => entry.State is AvailabilityState.Available && Fits(entry.EffectivePricing, budget))];
    }

    /// <summary>Every offered chat model on a connection the run's person may use in this space.</summary>
    public async Task<UsableModelsSnapshot> ListUsableModels(CancellationToken cancellationToken)
    {
        var allConnections = await connections.ListConnections(cancellationToken);
        var usableSignIns = await UsableSignIns(allConnections, cancellationToken);
        List<ModelConnection> usableConnections = [.. allConnections.Where(connection => IsUsable(connection, usableSignIns))];
        var usableById = usableConnections.ToDictionary(connection => connection.Id);
        var catalog = await connections.ListAvailableCatalog(cancellationToken);
        List<UsableModelCandidate> models =
        [
            .. catalog
                .Where(entry => usableById.ContainsKey(entry.ModelConnectionId) && IsChatModel(entry))
                .Select(entry => new UsableModelCandidate(
                    usableById[entry.ModelConnectionId],
                    entry.Model,
                    string.IsNullOrWhiteSpace(entry.DisplayName) ? entry.Model : entry.DisplayName,
                    entry)),
        ];
        HashSet<Guid> connectionsWithCatalog = [.. models.Select(candidate => candidate.Connection.Id)];

        foreach (var connection in usableConnections)
        {
            if (connectionsWithCatalog.Contains(connection.Id) || string.IsNullOrWhiteSpace(connection.DefaultModel))
            {
                continue;
            }

            var defaultModel = connection.DefaultModel.Trim();

            if (await connections.FindCatalogEntry(connection.Id, defaultModel, cancellationToken) is null)
            {
                models.Add(new(connection, defaultModel, defaultModel));
            }
        }

        return new(allConnections, usableConnections, models);
    }

    /// <summary>True when the conversation has an effort or web search of its own, over the bot's.</summary>
    public static bool HasOptions(ChatThread? thread) => thread is { ReasoningEffort: not null } or { WebSearch: not null };

    /// <summary>Why a connection is not currently usable by the run's person, or null when it is.</summary>
    public async Task<string?> FindConnectionProblem(ModelConnection connection, CancellationToken cancellationToken) =>
        ConnectionProblem(
            connection,
            credentials.FindSignIn(connection.Kind) is null || await HasActiveSignIn(connection.Id, cancellationToken));

    /// <summary>
    /// Every connection of the space the run's person cannot use, none hidden, each with the sentence that says why
    /// and whether signing in is what is missing. The cost limit is not a reason: it narrows a conversation's models,
    /// not a connection.
    /// </summary>
    public async Task<List<UnavailableConnection>> ListUnavailable(CancellationToken cancellationToken)
    {
        var allConnections = await connections.ListConnections(cancellationToken);
        var usableSignIns = await UsableSignIns(allConnections, cancellationToken);
        return
        [
            .. allConnections
                .Where(connection => !IsUsable(connection, usableSignIns))
                .Select(connection => new UnavailableConnection(
                    connection,
                    KindName(connection),
                    ConnectionProblem(connection, usableSignIns.Contains(connection.Id)) ?? "This model connection cannot be used.",
                    credentials.FindSignIn(connection.Kind) is not null && !usableSignIns.Contains(connection.Id))),
        ];
    }

    /// <summary>What a person calls the connection's kind of provider; the kind itself when no provider is registered.</summary>
    public string KindName(ModelConnection connection) =>
        providers.Find(connection.Kind)?.Descriptor.DisplayName ?? connection.Kind;

    /// <summary>
    /// Every chat model the run's person may use in the space, on every connection, and the connections they cannot
    /// use yet. No cost filter: this is the list the bot editor chooses from.
    /// </summary>
    public async Task<ModelChoices> ListSpaceModels(CancellationToken cancellationToken)
    {
        var snapshot = await ListUsableModels(cancellationToken);
        var starred = await ListFavorites(cancellationToken);
        var unavailable = await ListUnavailable(cancellationToken);
        return new(
            [.. snapshot.Models.Select(candidate => ToOption(
                candidate.Connection.Id,
                candidate.Model,
                candidate.DisplayName,
                candidate.Connection.Name,
                KindName(candidate.Connection),
                candidate.Entry,
                starred))],
            [.. unavailable.Select(connection => connection.ToResponse())]);
    }

    /// <summary>The models the run's person starred in this space, as a connection and a model id.</summary>
    public async Task<HashSet<(Guid ConnectionId, string Model)>> ListFavorites(CancellationToken cancellationToken) =>
        tenant.UserId is { } userId && userId != Audience.Everyone
            ? await favorites.ListFavorites(userId, cancellationToken)
            : [];

    /// <summary>One offered model as a client reads it, with the efforts it takes and whether the person starred it.</summary>
    public static ConversationModelOption ToOption(
        ConversationModelCandidate candidate,
        HashSet<(Guid ConnectionId, string Model)> starred) =>
        ToOption(
            candidate.Entry.ModelConnectionId,
            candidate.Entry.Model,
            candidate.Entry.DisplayName,
            candidate.Provider,
            candidate.KindName,
            candidate.Entry,
            starred);

    /// <summary>Every offered model the conversation may choose, with its connection's name.</summary>
    public async Task<List<ConversationModelCandidate>> ListAllowedAcrossConnections(
        Bot bot,
        CancellationToken cancellationToken)
    {
        var allConnections = await connections.ListConnections(cancellationToken);
        var usableSignIns = await UsableSignIns(allConnections, cancellationToken);
        var listedConnections = allConnections
            .Where(connection => IsUsable(connection, usableSignIns))
            .ToDictionary(connection => connection.Id);
        var catalog = await connections.ListAvailableCatalog(cancellationToken);
        var budget = await Budget(bot, cancellationToken);
        return
        [
            .. catalog
                .Where(entry => listedConnections.ContainsKey(entry.ModelConnectionId)
                    && IsChatModel(entry)
                    && Fits(entry.EffectivePricing, budget))
                .Select(entry => new ConversationModelCandidate(
                    entry,
                    listedConnections[entry.ModelConnectionId].Name,
                    KindName(listedConnections[entry.ModelConnectionId]))),
        ];
    }

    /// <summary>
    /// Why the conversation may not answer through <paramref name="connectionId"/> with <paramref name="model"/>,
    /// in words for the person who chose it. Null when it may.
    /// </summary>
    public async Task<string?> FindProblem(
        Bot bot,
        Guid connectionId,
        string model,
        bool allConnections,
        CancellationToken cancellationToken)
    {
        if (!allConnections && connectionId != bot.ModelConnectionId)
        {
            return $"{bot.Name} cannot answer with {model}: it is not one of the models on the bot's model connection.";
        }

        if (await connections.FindConnection(connectionId, cancellationToken) is not { } connection)
        {
            return "That model connection is not available in this space.";
        }

        if (allConnections && ProviderProblem(connection) is { } refusal)
        {
            return refusal;
        }

        if (allConnections && connection.Status is ConnectionStatus.Disabled)
        {
            return "That model connection is disabled.";
        }

        if (allConnections && credentials.FindSignIn(connection.Kind) is not null
            && !await HasActiveSignIn(connection.Id, cancellationToken))
        {
            return $"Sign in to {connection.Name} before using its models.";
        }

        var entry = await connections.FindCatalogEntry(connectionId, model, cancellationToken);

        if (entry is not { State: AvailabilityState.Available })
        {
            return allConnections
                ? "That model is not offered by that connection."
                : $"{bot.Name} cannot answer with {model}: it is not one of the models on the bot's model connection.";
        }

        if (allConnections && !IsChatModel(entry))
        {
            return "That model is for voice calls, not written conversations.";
        }

        var budget = await Budget(bot, cancellationToken);
        return Fits(entry.EffectivePricing, budget)
            ? null
            : $"{entry.DisplayName} could cost more in one run than this space lets a run cost ({budget.MaxCost:0.00} {entry.EffectivePricing.Currency}).";
    }

    /// <summary>
    /// Checks the effort and web search a conversation asks of a model. Returns the sentence for the first thing the
    /// model cannot do, or null, and the effort as the model's own catalog writes it, so <c>HIGH</c> is stored as
    /// <c>high</c>. A model the catalog does not know takes neither. A null effort or web search follows the bot and asks
    /// nothing.
    /// </summary>
    public async Task<(string? Problem, string? ReasoningEffort)> CheckOptions(
        Guid connectionId,
        string model,
        string? reasoningEffort,
        string? webSearch,
        CancellationToken cancellationToken)
    {
        if (reasoningEffort is null && webSearch is null)
        {
            return (null, null);
        }

        var entry = await connections.FindCatalogEntry(connectionId, model, cancellationToken);
        var can = entry?.EffectiveCapabilities ?? new ModelCapabilities();
        var problem = ModelSettingsRules.FindProblem(reasoningEffort, webSearch, entry?.DisplayName ?? model, can);
        var written = reasoningEffort is { Length: > 0 }
            ? can.ReasoningEfforts.FirstOrDefault(level => string.Equals(level, reasoningEffort, StringComparison.OrdinalIgnoreCase)) ?? reasoningEffort
            : reasoningEffort;
        return (problem, written);
    }

    /// <summary>
    /// The bot's settings with what the given model cannot honor turned off. A conversation that answers on another
    /// connection never loses that connection for the sake of one setting: the setting is dropped for that run instead.
    /// The conversation's own reasoning effort and web search, when it has them, are laid over the bot's first, and the
    /// result is checked against the model again, so an effort the model no longer takes is dropped too. The bot's own
    /// stored settings are never changed.
    /// </summary>
    public async Task<ModelSettings> EffectiveSettings(
        Bot bot,
        Guid connectionId,
        string model,
        ChatThread? thread,
        CancellationToken cancellationToken)
    {
        var entry = await connections.FindCatalogEntry(connectionId, model, cancellationToken);
        var ownsModel = connectionId == bot.ModelConnectionId && string.Equals(model, bot.Model, StringComparison.Ordinal);
        var settings = ownsModel || entry is null ? bot.ModelSettings : ModelSettingsRules.WithoutUnsupported(bot.ModelSettings, entry);

        if (HasOptions(thread))
        {
            settings = WithConversationOptions(settings, thread);
            settings = entry is null ? WithoutUnknownAbilities(settings, thread) : ModelSettingsRules.WithoutUnsupported(settings, entry);
        }

        return settings;
    }

    /// <summary>
    /// The connection and model a run in the conversation answers with. A stored choice is checked again because a
    /// catalog, provider policy, or cost limit may have changed since it was made.
    /// </summary>
    public async Task<ConversationModelSelection> SelectionFor(
        ChatThread? thread,
        Bot bot,
        CancellationToken cancellationToken)
    {
        if (thread?.Model is not { } chosen)
        {
            return new(bot.ModelConnectionId, bot.Model);
        }

        var connectionId = thread.ModelConnectionId ?? bot.ModelConnectionId;
        return await FindProblem(
            bot,
            connectionId,
            chosen,
            allConnections: thread.ModelConnectionId is not null,
            cancellationToken) is null
            ? new(connectionId, chosen)
            : new(bot.ModelConnectionId, bot.Model);
    }

    #endregion

    #region Private Methods

    private static ConversationModelOption ToOption(
        Guid connectionId,
        string model,
        string name,
        string provider,
        string? kindName,
        ModelCatalogEntry? entry,
        HashSet<(Guid ConnectionId, string Model)> starred)
    {
        var can = entry?.EffectiveCapabilities;
        return new(
            model,
            name,
            connectionId,
            provider,
            ModelEffortLevels.InOrder(can?.ReasoningEfforts ?? []),
            can?.WebSearch ?? false,
            kindName,
            starred.Contains((connectionId, model)));
    }

    private string? ConnectionProblem(ModelConnection connection, bool signedIn)
    {
        if (ProviderProblem(connection) is { } refusal)
        {
            return refusal;
        }

        if (connection.Status is ConnectionStatus.Disabled)
        {
            return $"The model connection {connection.Name} is disabled.";
        }

        return credentials.FindSignIn(connection.Kind) is not null && !signedIn
            ? $"Sign in to {connection.Name} before using its models."
            : null;
    }

    /// <summary>The conversation's effort and web search over the bot's: null follows the bot, an empty effort sends none.</summary>
    private static ModelSettings WithConversationOptions(ModelSettings settings, ChatThread? thread) =>
        settings with
        {
            ReasoningEffort = thread?.ReasoningEffort switch
            {
                null => settings.ReasoningEffort,
                "" => null,
                var level => level,
            },
            WebSearch = Words.Read<WebSearchMode>(thread?.WebSearch) ?? settings.WebSearch,
        };

    // A model the catalog does not know is taken to have no efforts and no web search, as when it was chosen.
    private static ModelSettings WithoutUnknownAbilities(ModelSettings settings, ChatThread? thread) =>
        settings with
        {
            ReasoningEffort = thread?.ReasoningEffort is { Length: > 0 } ? null : settings.ReasoningEffort,
            WebSearch = thread?.WebSearch is "automatic" or "on" ? WebSearchMode.Off : settings.WebSearch,
        };

    /// <summary>The most tokens one of the bot's runs may use, and the most a run tree in the space may cost.</summary>
    private async Task<(int MaxTokens, decimal MaxCost)> Budget(Bot bot, CancellationToken cancellationToken)
    {
        var tokens = (await policies.GetRuns(bot.SpaceId, cancellationToken)).NarrowedBy(bot.RunLimits).MaxTokens;
        var cost = (await policies.GetDelegation(bot.SpaceId, cancellationToken)).MaxCost;
        return (tokens, cost);
    }

    /// <summary>
    /// A model fits when a run that used every token it may at the model's higher price would still cost no more than
    /// the tree may. A model with no known price is taken on trust, as the bot editor takes a model the catalog does
    /// not know. With no limit on tokens the price cannot bound a run, so every model fits and the tree's cost limit
    /// stops it as it runs.
    /// </summary>
    private static bool Fits(ModelPricing pricing, (int MaxTokens, decimal MaxCost) budget) =>
        budget.MaxTokens == int.MaxValue || Math.Max(pricing.InputPerMillion ?? 0, pricing.OutputPerMillion ?? 0) * budget.MaxTokens / 1_000_000m <= budget.MaxCost;

    private static bool IsChatModel(ModelCatalogEntry entry) =>
        !entry.Traits.Contains("voice-only", StringComparer.Ordinal);

    private string? ProviderProblem(ModelConnection connection) =>
        credentials.FindSignIn(connection.Kind) is { } signIn
            ? credentials.FindRefusal(signIn)
            : providers.Resolve(connection.Kind).Refusal;

    private bool IsUsable(ModelConnection connection, HashSet<Guid> usableSignIns) =>
        connection.Status is not ConnectionStatus.Disabled
        && ProviderProblem(connection) is null
        && (credentials.FindSignIn(connection.Kind) is null || usableSignIns.Contains(connection.Id));

    private async Task<HashSet<Guid>> UsableSignIns(
        IReadOnlyCollection<ModelConnection> listed,
        CancellationToken cancellationToken)
    {
        List<Guid> ids = [.. listed.Where(connection => credentials.FindSignIn(connection.Kind) is not null)
            .Select(connection => connection.Id)];

        if (ids.Count == 0 || tenant.UserId is not { } userId || userId == Audience.Everyone)
        {
            return [];
        }

        return [.. (await signIns.ListCredentials(ids, cancellationToken))
            .Where(credential => credential.Status is ModelSignInStatus.Active)
            .Select(credential => credential.ModelConnectionId)];
    }

    private async Task<bool> HasActiveSignIn(Guid connectionId, CancellationToken cancellationToken) =>
        tenant.UserId is { } userId
        && userId != Audience.Everyone
        && await signIns.GetCredential(connectionId, userId, cancellationToken) is { Status: ModelSignInStatus.Active };

    #endregion
}
