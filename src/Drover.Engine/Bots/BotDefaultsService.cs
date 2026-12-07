namespace Drover.Engine.Bots;

/// <summary>
/// The outcome of saving a space's bot defaults: what is stored now, or why the save was refused. <see cref="Stale"/>
/// is the list of bots the save would bring down as it is now, when it no longer matches the one the person saw.
/// None of them when the space is gone.
/// </summary>
public sealed record BotDefaultsSave(SpaceBotDefaultsResponse? Defaults, string? Problem = null, BotDefaultsPreview? Stale = null);

/// <summary>
/// The outcome of "Apply to all bots": the bots changed, or why nothing was. <see cref="Stale"/> is the list as it is
/// now when it no longer matches the one the person saw, so they can look again before anything changes.
/// </summary>
public sealed record BotDefaultsApply(IReadOnlyList<BotDefaultsChange>? Changed, string? Problem = null, BotDefaultsPreview? Stale = null);

/// <summary>
/// A space's bot defaults: what a new bot starts with, whoever makes it (<see cref="BotService.Create"/> reads them),
/// and "Apply to all bots", which lists every bot one setting's default would change and then changes exactly those.
/// Every member reads the defaults; owners and admins change and apply them, and the endpoint checks the role. A save
/// is checked as a bot's own setting is, so no default loosens a deployment rule. Every change to a default, and every
/// bot changed by applying one, is recorded in the audit log. Runs in the caller's tenant scope.
/// </summary>
public sealed class BotDefaultsService(
    AccountRepository accounts,
    BotRepository bots,
    ModelConnectionRepository connections,
    BotService botService,
    PolicyService policies,
    AuditLog audit,
    ILogger<BotDefaultsService> logger)
{
    #region Constants

    public const string ChangedAction = "space.bot_defaults_changed";

    public const string AppliedAction = "space.bot_defaults_applied";

    public const string ModelSetting = "model";

    public const string MemorySetting = "memory";

    public const string VoiceSetting = "voice";

    public const string SandboxSetting = "sandbox";

    public const string LimitsSetting = "limits";

    /// <summary>The list a save shows of the bots a locked default brings down.</summary>
    public const string LockSetting = "lock";

    public const string UnreadableLimit = "Write model calls and tokens as whole numbers above zero and handoffs as a whole number from zero, or leave a limit empty for the space's.";

    public const string UnknownSetting = "Choose model, memory, voice, sandbox, or limits.";

    public const string ListChanged = "The bots changed since the list was made. Look at the new list before applying.";

    #endregion

    #region Properties

    public static IReadOnlyList<string> Settings { get; } = [ModelSetting, MemorySetting, VoiceSetting, SandboxSetting, LimitsSetting];

    #endregion

    #region Public Methods

    public async Task<SpaceBotDefaultsResponse?> Get(Guid spaceId, CancellationToken cancellationToken) =>
        await accounts.GetSpace(spaceId, cancellationToken) is { } space ? ToResponse(space.Settings.BotDefaults) : null;

    /// <summary>
    /// The bots saving <paramref name="body"/> would bring down to a default the space does not let bots loosen, with
    /// what each becomes, before anything is saved. Empty when the save changes no bot. Null when the space is gone.
    /// </summary>
    public async Task<(BotDefaultsPreview? Preview, string? Problem)> PreviewSave(Guid spaceId, BotDefaultsBody body, CancellationToken cancellationToken)
    {
        if (FindBodyProblem(body) is { } problem)
        {
            return (null, problem);
        }

        if (await accounts.GetSpace(spaceId, cancellationToken) is null)
        {
            return (null, null);
        }

        var changes = await ListTightenings(Read(body)!, cancellationToken);
        return (new(LockSetting, changes, Fingerprint(LockSetting, changes)), null);
    }

    /// <summary>
    /// Stores the space's defaults. A bot at or under a default keeps what it has. A default the space does not let
    /// bots loosen is a ceiling: every bot above it is brought down to it in the same save, through
    /// <c>BotService.Update</c> as a person's edit is, so its sandbox is retired where it changes and each bot's change
    /// is in the audit log. Those bots must be the ones the person saw (<paramref name="fingerprint"/>, from
    /// <see cref="PreviewSave"/>); otherwise nothing is saved and the list as it is now comes back. If any bot cannot
    /// be brought down, nothing is saved: the caller's scope rolls back. The caller is an owner or admin.
    /// </summary>
    public async Task<BotDefaultsSave> Set(Guid spaceId, BotDefaultsBody body, string? fingerprint, AuditActor actor, CancellationToken cancellationToken)
    {
        if (FindBodyProblem(body) is { } unreadable)
        {
            return new(null, unreadable);
        }

        var defaults = Read(body)!;

        if (await accounts.GetSpaceForUpdate(spaceId, cancellationToken) is not { } space)
        {
            return new(null);
        }

        if (await botService.FindDefaultsProblem(defaults, space.Settings.BotDefaults, space.Settings, cancellationToken) is { } problem)
        {
            return new(null, problem);
        }

        // Taken before any bot is read, so no bot is made, moved or saved between the list and the change, and before
        // any sandbox row is retired.
        await bots.LockTree(cancellationToken);
        var tightened = await ListTightenings(defaults, cancellationToken);
        var expected = Fingerprint(LockSetting, tightened);

        if (tightened.Count > 0 && !string.Equals(fingerprint, expected, StringComparison.Ordinal))
        {
            return new(null, ListChanged, new(LockSetting, tightened, expected));
        }

        var before = Snapshot(space.Settings.BotDefaults);
        space.Settings = space.Settings with { BotDefaults = defaults };

        foreach (var change in tightened)
        {
            if (await botService.FindBotView(change.BotId, cancellationToken) is not { } view)
            {
                return new(null, ListChanged, new(LockSetting, tightened, expected));
            }

            var made = await botService.Update(change.BotId, Tightened(view, defaults), actor, keepRetiredSheet: true, cancellationToken);
            if (made.Problem is { } refused)
            {
                return new(null, Refused(change.BotName, refused));
            }
        }

        var about = tightened.Count == 0 ? null : new JsonObject { ["bot_ids"] = BotIds(tightened) };
        if (audit.Record(actor, ChangedAction, AuditTargets.Space, space.Id, before, Snapshot(defaults), about))
        {
            logger.LogInformation("Bot defaults of space {SpaceId} changed; {Count} bots brought down to them", space.Id, tightened.Count);
        }

        return new(ToResponse(defaults));
    }

    /// <summary>Every bot whose <paramref name="setting"/> differs from the space's default, with what it becomes. Null for a setting that is not one.</summary>
    public async Task<BotDefaultsPreview?> Preview(Guid spaceId, string setting, CancellationToken cancellationToken)
    {
        if (!Settings.Contains(setting) || await accounts.GetSpace(spaceId, cancellationToken) is not { } space)
        {
            return null;
        }

        var changes = await ListChanges(setting, space.Settings.BotDefaults, cancellationToken);
        return new(setting, changes, Fingerprint(setting, changes));
    }

    /// <summary>
    /// Sets the request's setting to the space's default on exactly the bots the preview named by the request's
    /// fingerprint listed. Each bot is changed through <c>BotService.Update</c>, the path a
    /// person's edit takes, so every check holds and each bot's change is in the audit log. If any bot refuses, nothing
    /// changes: the caller's scope rolls back. The caller is an owner or admin.
    /// </summary>
    public async Task<BotDefaultsApply> Apply(Guid spaceId, ApplyBotDefaultsRequest request, AuditActor actor, CancellationToken cancellationToken)
    {
        if (!Settings.Contains(request.Setting))
        {
            return new(null, UnknownSetting);
        }

        if (await accounts.GetSpaceForUpdate(spaceId, cancellationToken) is not { } space)
        {
            return new(null);
        }

        // Taken before any bot is read, so no bot is made, moved or saved between the list and the change, and before
        // any sandbox row is retired.
        await bots.LockTree(cancellationToken);
        var defaults = space.Settings.BotDefaults;
        var changes = await ListChanges(request.Setting, defaults, cancellationToken);
        var fingerprint = Fingerprint(request.Setting, changes);

        if (!string.Equals(fingerprint, request.Fingerprint, StringComparison.Ordinal))
        {
            return new(null, ListChanged, new(request.Setting, changes, fingerprint));
        }

        foreach (var change in changes)
        {
            if (await botService.FindBotView(change.BotId, cancellationToken) is not { } view)
            {
                return new(null, ListChanged, new(request.Setting, changes, fingerprint));
            }

            // The bot's retired animation sheet is kept as it is: an old picture never stops a default being applied.
            var made = await botService.Update(change.BotId, WithDefault(view, request.Setting, defaults), actor, keepRetiredSheet: true, cancellationToken);
            if (made.Problem is { } refused)
            {
                return new(null, Refused(change.BotName, refused));
            }
        }

        if (changes.Count == 0)
        {
            return new(changes);
        }

        var about = new JsonObject { ["setting"] = request.Setting, ["bot_ids"] = BotIds(changes) };
        audit.Record(actor, AppliedAction, AuditTargets.Space, spaceId, null, Snapshot(defaults), about);
        logger.LogInformation("Bot default {Setting} applied to {Count} bots of space {SpaceId}", request.Setting, changes.Count, spaceId);
        return new(changes);
    }

    #endregion

    #region Private Methods

    // One bot that could not be changed stops the whole save or apply, so the person is told which bot, why, and what
    // to do; nothing else changed.
    private static string Refused(string botName, string problem) =>
        $"{botName} could not be changed: {problem} Fix that in {botName}'s editor, then try again. No bot was changed.";

    private static JsonArray BotIds(IReadOnlyList<BotDefaultsChange> changes) =>
        [.. changes.Select(JsonNode? (change) => JsonValue.Create(change.BotId))];

    // Every bot above a memory or sandbox default the space does not let bots loosen, with what it has and what it
    // becomes, naming only the parts that change.
    private async Task<List<BotDefaultsChange>> ListTightenings(BotDefaults defaults, CancellationToken cancellationToken)
    {
        List<BotDefaultsChange> changes = [];

        foreach (var bot in await bots.ListBots(cancellationToken))
        {
            var memory = defaults.MemoryCeiling(bot.MemorySettings.Enabled);
            var (policy, network, desktop) = defaults.SandboxCeiling(bot.SandboxPolicy, bot.SandboxSettings.Network, bot.SandboxSettings.Desktop);
            var open = defaults with { SandboxChangeable = true };
            var current = open.SandboxCeiling(bot.SandboxPolicy, bot.SandboxSettings.Network, bot.SandboxSettings.Desktop);
            List<string> now = [];
            List<string> after = [];

            if (memory != bot.MemorySettings.Enabled)
            {
                now.Add(MemoryWords(bot.MemorySettings.Enabled));
                after.Add(MemoryWords(memory));
            }

            if ((policy, network, desktop) != current)
            {
                now.Add(SandboxWords(current.Policy, current.Network, current.Desktop));
                after.Add(SandboxWords(policy, network, desktop));
            }

            if (now.Count > 0)
            {
                changes.Add(new(bot.Id, bot.Name, string.Join("; ", now), string.Join("; ", after)));
            }
        }

        return changes;
    }

    // The bot as it is, with memory and sandbox brought down to the space's ceiling.
    private static BotEdit Tightened(BotView view, BotDefaults defaults)
    {
        var bot = view.Bot;
        var (policy, network, desktop) = defaults.SandboxCeiling(bot.SandboxPolicy, bot.SandboxSettings.Network, bot.SandboxSettings.Desktop);
        return BotEdit.Keeping(view) with
        {
            MemorySettings = bot.MemorySettings with { Enabled = defaults.MemoryCeiling(bot.MemorySettings.Enabled) },
            SandboxPolicy = policy,
            SandboxSettings = bot.SandboxSettings with
            {
                Network = network,
                Desktop = desktop,
                ScreenReader = desktop ? bot.SandboxSettings.ScreenReader : null,
            },
            SandboxSharedWith = policy is SandboxPolicy.Named ? view.SandboxSharedWith : [],
        };
    }

    private async Task<List<BotDefaultsChange>> ListChanges(string setting, BotDefaults defaults, CancellationToken cancellationToken)
    {
        if (setting is ModelSetting && defaults.ModelConnectionId is null)
        {
            return [];
        }

        var names = (await connections.ListConnections(cancellationToken)).ToDictionary(connection => connection.Id, connection => connection.Name);
        List<BotDefaultsChange> changes = [];

        foreach (var bot in await bots.ListBots(cancellationToken))
        {
            var (now, after) = setting switch
            {
                ModelSetting => (ModelWords(bot.ModelConnectionId, bot.Model, names), ModelWords(defaults.ModelConnectionId!.Value, defaults.Model!, names)),
                MemorySetting => (MemoryWords(bot.MemorySettings.Enabled), MemoryWords(defaults.MemoryEnabled)),
                VoiceSetting => (VoiceWords(bot.Voice), VoiceWords(defaults.Voice)),
                SandboxSetting => (SandboxWords(bot.SandboxPolicy, bot.SandboxSettings.Network, bot.SandboxSettings.Desktop), SandboxWords(defaults.SandboxPolicy, defaults.SandboxNetwork, defaults.SandboxDesktop)),
                _ => (LimitWords(bot.RunLimits.MaxSteps, bot.RunLimits.MaxTokens, bot.RunLimits.MaxDelegations), LimitWords(defaults.MaxSteps, defaults.MaxTokens, defaults.MaxDelegations)),
            };

            if (Differs(setting, bot, defaults))
            {
                changes.Add(new(bot.Id, bot.Name, now, after));
            }
        }

        return changes;
    }

    private static bool Differs(string setting, Bot bot, BotDefaults defaults) => setting switch
    {
        ModelSetting => bot.ModelConnectionId != defaults.ModelConnectionId || !string.Equals(bot.Model, defaults.Model, StringComparison.Ordinal),
        MemorySetting => bot.MemorySettings.Enabled != defaults.MemoryEnabled,
        VoiceSetting => bot.Voice != defaults.Voice,
        // Without a sandbox, its network and screen mean nothing, so two bots with none are the same.
        SandboxSetting => bot.SandboxPolicy != defaults.SandboxPolicy
            || (bot.SandboxPolicy is not SandboxPolicy.None
                && (bot.SandboxSettings.Network != defaults.SandboxNetwork || bot.SandboxSettings.Desktop != defaults.SandboxDesktop)),
        _ => bot.RunLimits.MaxSteps != defaults.MaxSteps
            || bot.RunLimits.MaxTokens != defaults.MaxTokens
            || bot.RunLimits.MaxDelegations != defaults.MaxDelegations,
    };

    // The bot as it is, with only the one setting taken from the defaults.
    private static BotEdit WithDefault(BotView view, string setting, BotDefaults defaults)
    {
        var edit = BotEdit.Keeping(view);
        var bot = view.Bot;
        return setting switch
        {
            ModelSetting => edit with { ModelConnectionId = defaults.ModelConnectionId!.Value, Model = defaults.Model! },
            MemorySetting => edit with { MemorySettings = bot.MemorySettings with { Enabled = defaults.MemoryEnabled } },
            VoiceSetting => edit with { Voice = defaults.Voice },
            SandboxSetting => edit with
            {
                SandboxPolicy = defaults.SandboxPolicy,
                SandboxSettings = bot.SandboxSettings with
                {
                    Network = defaults.StartingSandbox().Network,
                    Desktop = defaults.StartingSandbox().Desktop,
                    ScreenReader = defaults.StartingSandbox().Desktop ? bot.SandboxSettings.ScreenReader : null,
                },
                SandboxSharedWith = [],
            },
            _ => edit with
            {
                RunLimits = bot.RunLimits with
                {
                    MaxSteps = defaults.MaxSteps,
                    MaxTokens = defaults.MaxTokens,
                    MaxDelegations = defaults.MaxDelegations,
                    UncappedUsageAcknowledged = defaults.MaxTokens is null && bot.RunLimits.UncappedUsageAcknowledged,
                },
            },
        };
    }

    // A hash of the setting and every row, in order: two lists with the same fingerprint change the same bots the same way.
    private static string Fingerprint(string setting, IReadOnlyList<BotDefaultsChange> changes)
    {
        var text = new StringBuilder(setting);
        foreach (var change in changes)
        {
            text.Append('\n').Append(change.BotId).Append('|').Append(change.Now).Append('|').Append(change.After);
        }

        return Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(text.ToString())))[..32];
    }

    private SpaceBotDefaultsResponse ToResponse(BotDefaults defaults) =>
        new(
            new BotDefaultsBody(
                defaults.ModelConnectionId,
                defaults.Model,
                defaults.MemoryEnabled,
                defaults.MemoryChangeable,
                defaults.Voice is { } voice ? new BotVoiceBody(ToBody(voice.Speak), ToBody(voice.Live)) : null,
                Words.Of(defaults.SandboxPolicy),
                Words.Of(defaults.SandboxNetwork),
                defaults.SandboxDesktop,
                defaults.SandboxChangeable,
                defaults.MaxSteps,
                defaults.MaxTokens,
                defaults.MaxDelegations,
                defaults.LimitsChangeable),
            policies.Deployment.AllowOpenSandboxNetwork,
            policies.Deployment.AllowDesktopSandboxes);

    private static string? FindBodyProblem(BotDefaultsBody body) =>
        Read(body) is null
            ? "A sandbox is none, private, or subtree, and its network is off or open."
            : body.MaxSteps is <= 0 || body.MaxTokens is <= 0 || body.MaxDelegations is < 0
                ? UnreadableLimit
                : null;

    // The body as the space will store it, or null when a word names nothing. With no sandbox, its network and screen
    // mean nothing, so they are stored as off.
    private static BotDefaults? Read(BotDefaultsBody body)
    {
        if (Words.Read<SandboxPolicy>(body.SandboxPolicy) is not { } policy || Words.Read<NetworkAccess>(body.SandboxNetwork) is not { } network)
        {
            return null;
        }

        var model = string.IsNullOrWhiteSpace(body.Model) ? null : body.Model.Trim();
        return new()
        {
            ModelConnectionId = model is null ? null : body.ModelConnectionId,
            Model = body.ModelConnectionId is null ? null : model,
            MemoryEnabled = body.MemoryEnabled,
            MemoryChangeable = body.MemoryChangeable,
            Voice = body.Voice is { Speak: null, Live: null } or null ? null : new BotVoice { Speak = Read(body.Voice.Speak), Live = Read(body.Voice.Live) },
            SandboxPolicy = policy,
            SandboxNetwork = policy is SandboxPolicy.None ? NetworkAccess.Off : network,
            SandboxDesktop = policy is not SandboxPolicy.None && body.SandboxDesktop,
            SandboxChangeable = body.SandboxChangeable,
            MaxSteps = body.MaxSteps,
            MaxTokens = body.MaxTokens,
            MaxDelegations = body.MaxDelegations,
            LimitsChangeable = body.LimitsChangeable,
        };
    }

    private static VoiceChoice? Read(VoiceChoiceBody? body) =>
        body is null
            ? null
            : new(body.ConnectionId, body.Model?.Trim() ?? string.Empty, string.IsNullOrWhiteSpace(body.Voice) ? null : body.Voice.Trim());

    private static VoiceChoiceBody? ToBody(VoiceChoice? choice) =>
        choice is null ? null : new(choice.ConnectionId, choice.Model, choice.Voice);

    private static JsonObject Snapshot(BotDefaults defaults) =>
        new()
        {
            ["model_connection_id"] = defaults.ModelConnectionId?.ToString(),
            ["model"] = defaults.Model,
            ["memory_enabled"] = defaults.MemoryEnabled,
            ["memory_changeable"] = defaults.MemoryChangeable,
            ["voice_speak"] = defaults.Voice?.Speak is { } speak ? $"{speak.ConnectionId}/{speak.Model}/{speak.Voice}" : null,
            ["voice_live"] = defaults.Voice?.Live is { } live ? $"{live.ConnectionId}/{live.Model}/{live.Voice}" : null,
            ["sandbox_policy"] = Words.Of(defaults.SandboxPolicy),
            ["sandbox_network"] = Words.Of(defaults.SandboxNetwork),
            ["sandbox_desktop"] = defaults.SandboxDesktop,
            ["sandbox_changeable"] = defaults.SandboxChangeable,
            ["max_steps"] = defaults.MaxSteps,
            ["max_tokens"] = defaults.MaxTokens,
            ["max_delegations"] = defaults.MaxDelegations,
            ["limits_changeable"] = defaults.LimitsChangeable,
        };

    private static string ModelWords(Guid connectionId, string model, Dictionary<Guid, string> names) =>
        names.TryGetValue(connectionId, out var name) ? $"{model} on {name}" : model;

    private static string MemoryWords(bool enabled) => enabled ? "Remembers people" : "Remembers nothing";

    private static string VoiceWords(BotVoice? voice)
    {
        if (voice is null)
        {
            return "The space's voice";
        }

        List<string> parts = [];
        if (voice.Speak is { } speak)
        {
            parts.Add($"reads aloud with {speak.Model}{(speak.Voice is { } named ? $" ({named})" : string.Empty)}");
        }

        if (voice.Live is { } live)
        {
            parts.Add($"calls with {live.Model}{(live.Voice is { } named ? $" ({named})" : string.Empty)}");
        }

        var words = string.Join(", ", parts);
        return $"{char.ToUpperInvariant(words[0])}{words[1..]}";
    }

    private static string SandboxWords(SandboxPolicy policy, NetworkAccess network, bool desktop)
    {
        var who = policy switch
        {
            SandboxPolicy.None => "No sandbox",
            SandboxPolicy.Private => "Own sandbox",
            SandboxPolicy.Subtree => "Sandbox shared with the bots beneath",
            _ => "Sandbox shared with named bots",
        };

        if (policy is SandboxPolicy.None)
        {
            return who;
        }

        var reach = network switch
        {
            NetworkAccess.Open => "open internet",
            NetworkAccess.Allowlist => "named hosts",
            _ => "no network",
        };
        return desktop ? $"{who}, {reach}, with a screen" : $"{who}, {reach}";
    }

    private static string LimitWords(int? steps, int? tokens, int? handoffs)
    {
        List<string> parts = [];
        if (steps is { } calls)
        {
            parts.Add(calls == 1 ? "1 model call" : string.Create(CultureInfo.InvariantCulture, $"{calls:N0} model calls"));
        }

        if (tokens is { } used)
        {
            parts.Add(string.Create(CultureInfo.InvariantCulture, $"{used:N0} tokens"));
        }

        if (handoffs is { } given)
        {
            parts.Add(given == 1 ? "1 handoff" : string.Create(CultureInfo.InvariantCulture, $"{given:N0} handoffs"));
        }

        return parts.Count == 0 ? "The space's limits" : string.Join(", ", parts);
    }

    #endregion
}
