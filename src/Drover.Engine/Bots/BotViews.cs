namespace Drover.Engine.Bots;

/// <summary>
/// Bots, their tools, and their schedules as the API returns them, and requests read into Drover's own types.
/// </summary>
public static class BotViews
{
    #region Public Methods

    public static BotDetail ToDetail(this BotView view)
    {
        var bot = view.Bot;
        return new(
            bot.Id,
            bot.Name,
            bot.Handle,
            bot.Avatar.ToBody(),
            bot.DescriptionForBots,
            bot.Instructions,
            bot.ModelConnectionId,
            bot.Model,
            new ModelSettingsBody(
                bot.ModelSettings.Temperature,
                bot.ModelSettings.MaxOutputTokens,
                bot.ModelSettings.ReasoningEffort,
                Words.Of(bot.ModelSettings.WebSearch),
                bot.ModelSettings.StructuredOutput,
                [.. bot.ModelSettings.Fallbacks.Select(fallback => new ModelFallbackBody(fallback.ConnectionId, fallback.Model))],
                bot.ModelSettings.UseSpaceFallbacks),
            new MemorySettingsBody(
                bot.MemorySettings.Enabled,
                Words.Of(bot.MemorySettings.Compaction),
                bot.MemorySettings.CompactAtTokens,
                bot.MemorySettings.KeepRecentMessages,
                bot.MemorySettings.MaxNoteCharacters,
                bot.MemorySettings.MaxNotesCharacters,
                bot.MemorySettings.CompactAtPercent),
            Words.Of(bot.SandboxPolicy),
            new SandboxSettingsBody(
                Words.Of(bot.SandboxSettings.Network),
                bot.SandboxSettings.AllowedHosts,
                bot.SandboxSettings.IdleTimeoutMinutes,
                bot.SandboxSettings.Desktop,
                bot.SandboxSettings.ScreenReader is { } reader ? new ScreenReaderBody(reader.ModelConnectionId, reader.Model) : null,
                bot.SandboxSettings.Size,
                bot.SandboxSettings.Cpu,
                bot.SandboxSettings.MemoryMb),
            view.SandboxSharedWith,
            Words.Of(bot.Status),
            bot.ParentBotId,
            bot.Depth,
            new BuildLimitsBody(bot.BuildLimits.MaxChildren, bot.BuildLimits.MaxDepthBelow),
            new RunLimitsBody(bot.RunLimits.MaxSteps, bot.RunLimits.MaxTokens, bot.RunLimits.MaxDelegations, MaxJudgedChecks: bot.RunLimits.MaxJudgedChecks),
            bot.CreatedByUserId,
            bot.CreatedByBotId,
            bot.HandleChosen,
            bot.AcceptsBotRequests,
            bot.SuggestRules,
            bot.InitiativeAllowed,
            bot.Voice is { } voice ? new BotVoiceBody(ToBody(voice.Speak), ToBody(voice.Live)) : null,
            bot.IgnoresSpaceInstructions,
            ApprovalLevelWord(bot.ApprovalLevel))
        {
            SimliFaceId = bot.Avatar.SimliFaceId,
            TalkingAvatarId = bot.Avatar.TalkingAvatarId,
        };
    }

    /// <summary>
    /// The request as an edit. A part the request leaves out keeps the bot's stored value, so a client that knows
    /// only some parts cannot wipe the others; a word that names nothing becomes null, which the service refuses.
    /// </summary>
    public static BotEdit ToEdit(this UpdateBotRequest request, BotView current)
    {
        var bot = current.Bot;
        return new(
            request.Name ?? bot.Name,
            request.Handle ?? bot.Handle,
            request.Avatar is { } avatar
                ? new BotAvatar
                {
                    Emoji = string.IsNullOrWhiteSpace(avatar.Emoji) ? null : avatar.Emoji,
                    FileId = avatar.FileId,
                    SheetFileId = avatar.SheetFileId,
                    Sheet = avatar.Sheet?.ToSheet(),
                }
                : bot.Avatar,
            request.DescriptionForBots ?? bot.DescriptionForBots,
            request.Instructions ?? bot.Instructions,
            request.ModelConnectionId ?? bot.ModelConnectionId,
            request.Model ?? bot.Model,
            request.ModelSettings is { } model ? Read(model) : bot.ModelSettings,
            request.MemorySettings is { } memory ? Read(memory) : bot.MemorySettings,
            request.SandboxPolicy is { } policy ? Words.Read<SandboxPolicy>(policy) : bot.SandboxPolicy,
            request.SandboxSettings is { } sandbox ? Read(sandbox) : bot.SandboxSettings,
            request.SandboxSharedWith ?? current.SandboxSharedWith,
            request.BuildLimits is { } limits ? new BuildLimits { MaxChildren = limits.MaxChildren, MaxDepthBelow = limits.MaxDepthBelow } : bot.BuildLimits,
            request.RunLimits is { } runs ? new RunLimits { MaxSteps = runs.MaxSteps, MaxTokens = runs.MaxTokens, MaxDelegations = runs.MaxDelegations, MaxJudgedChecks = runs.MaxJudgedChecks } : bot.RunLimits)
        {
            HandleFollowsName = request.HandleFollowsName,
            AcceptsBotRequests = request.AcceptsBotRequests,
            SuggestRules = request.SuggestRules,
            InitiativeAllowed = request.InitiativeAllowed,
            IgnoresSpaceInstructions = request.IgnoresSpaceInstructions,
            ApprovalLevel = request.ApprovalLevel,
            SimliFaceId = request.SimliFaceId,
            TalkingAvatarId = request.TalkingAvatarId,
            Voice = request.Voice is { } voice ? Read(voice) : bot.Voice,
        };
    }

    /// <summary>A bot's own approval level as the API spells it: the level's word, or "space" when it follows its space.</summary>
    public static string ApprovalLevelWord(ApprovalLevel? level) =>
        level is { } own ? ApprovalLevels.Name(own) : ApprovalLevels.FollowSpaceName;

    /// <summary>A bot's look as the API returns it.</summary>
    public static BotAvatarBody ToBody(this BotAvatar avatar) =>
        new(avatar.Emoji, avatar.FileId, avatar.SheetFileId, avatar.Sheet?.ToBody(),
            LiveFace: avatar.SimliFaceId is not null || avatar.TalkingAvatarId is not null);

    /// <summary>A sheet as the API carries it.</summary>
    public static SpriteSheetBody ToBody(this SpriteSheet sheet) =>
        new(
            sheet.FrameWidth,
            sheet.FrameHeight,
            sheet.States.ToDictionary(
                entry => entry.Key,
                entry => (IReadOnlyList<SpriteFrameBody>)
                [
                    .. entry.Value.Select(frame =>
                        new SpriteFrameBody(frame.Frame, frame.Milliseconds, frame.X, frame.Y, frame.Turn, frame.Zoom)),
                ]));

    /// <summary>A sheet the API carried, as the domain holds it.</summary>
    public static SpriteSheet ToSheet(this SpriteSheetBody body)
    {
        var states = body.States is { } carried
            ? carried
            : new Dictionary<string, IReadOnlyList<SpriteFrameBody>>();
        Dictionary<string, IReadOnlyList<SpriteFrame>> normalized = [];
        foreach (var (name, frames) in states)
        {
            List<SpriteFrame> read = frames is null
                ? []
                : [.. frames.Select(frame =>
                    new SpriteFrame(frame.Frame, frame.Milliseconds, frame.X, frame.Y, frame.Turn, frame.Zoom))];
            normalized[BotLookStates.Read(name) ?? name] = read;
        }

        return new()
        {
            FrameWidth = body.FrameWidth,
            FrameHeight = body.FrameHeight,
            States = normalized,
        };
    }

    public static BotToolEntry ToEntry(this BotToolView view)
    {
        var reviewed = view.NeedsReview && view.Tool.ReviewedDefinition is { } kept ? kept.Deserialize<ReviewedToolDefinition>() : null;
        return new(
            view.Tool.Id,
            view.Tool.Name,
            string.IsNullOrWhiteSpace(view.Tool.Title) ? view.Tool.Name : view.Tool.Title,
            view.Tool.Description,
            view.Tool.SourceKind is ToolSourceKind.Builtin ? "builtin" : "connection",
            view.Connection?.Id,
            view.Connection?.Name,
            Words.Of(view.Tool.SensitivityOn(view.Connection)),
            GrantService.Word(view.Own),
            GrantService.Word(view.Ceiling),
            view.CeilingBotName,
            Words.Of(view.Tool.State),
            view.AlwaysAsks)
        {
            NeedsReview = view.NeedsReview,
            DefinitionHash = view.Tool.DefinitionHash,
            Reviewed = reviewed is null ? null : new ToolDefinitionSnapshot(reviewed.Title, reviewed.Description, reviewed.InputSchema),
        };
    }

    /// <summary>
    /// A schedule as its response. The last run's id, conversation, and reason are given only with
    /// <paramref name="lastRun"/>, which is there only when the caller can see that run's conversation.
    /// </summary>
    public static BotScheduleResponse ToResponse(this BotSchedule schedule, RunGlance? lastRun = null) =>
        new(
            schedule.Id,
            schedule.BotId,
            schedule.OwnerUserId,
            schedule.Cron,
            schedule.TimeZone,
            schedule.Prompt,
            Words.Of(schedule.ThreadMode),
            schedule.Enabled,
            schedule.NextRunAt,
            lastRun is null ? null : schedule.LastRunId,
            schedule.LastRunAt,
            lastRun is { Silent: true } ? "silent" : LastOutcome(schedule, lastRun?.Status),
            lastRun?.ThreadId,
            lastRun?.Reason,
            Words.Of(schedule.Trigger),
            schedule.CallKey is { } key ? $"{RoutineCallPaths.Prefix}{key}" : null,
            schedule.CallsDay,
            schedule.CallsToday,
            schedule.CallsRefusedToday)
        {
            CallAuth = CallSettings.Read<RoutineCallAuth>(schedule.CallAuthJson),
            EventFilter = CallSettings.Read<RoutineEventFilter>(schedule.EventFilterJson),
            AcceptingCalls = schedule.AcceptingCalls,
            MaxCallsPerDay = schedule.MaxCallsPerDay,
            CallsStartedToday = schedule.CallsStartedToday,
            CallsFilteredToday = schedule.CallsFilteredToday,
            CallsRepeatedToday = schedule.CallsRepeatedToday,
            LastRefusal = CallSettings.Read<RoutineCallRefusal>(schedule.LastCallRefusalJson),
            EmailSenderRule = Words.Of(schedule.EmailSenderRule),
            EmailSenders = schedule.EmailSenders.Length == 0 ? null : schedule.EmailSenders,
        };

    public static BotScheduleResponse ToResponse(this ScheduleView view) => view.Schedule.ToResponse(view.LastRun) with { CallsADayCap = view.CallsADayCap };

    public static BotScheduleResponse ToResponse(this ScheduleChange change) =>
        change.Schedule!.ToResponse(change.LastRun) with
        {
            CallSecret = change.CallSecret,
            CallsADayCap = change.CallsADayCap,
            EmailAddress = change.EmailAddress,
        };

    public static ScheduleEdit ToEdit(this BotScheduleBody body) =>
        new(
            body.Cron ?? string.Empty,
            body.TimeZone ?? string.Empty,
            body.Prompt ?? string.Empty,
            Words.Read<ScheduleThreadMode>(body.ThreadMode),
            body.Enabled,
            Trigger: body.Trigger is null ? ScheduleTrigger.Time : Words.Read<ScheduleTrigger>(body.Trigger),
            CallAuth: body.CallAuth,
            EventFilter: body.EventFilter,
            MaxCallsPerDay: body.MaxCallsPerDay,
            ClearMaxCallsPerDay: body.ClearMaxCallsPerDay,
            EmailSenderRule: Words.Read<EmailSenderRule>(body.EmailSenderRule),
            EmailSenders: body.EmailSenders);

    #endregion

    #region Private Methods

    /// <summary>
    /// A run the schedule started reads as that run's status when the caller can see it, and as "started" when it
    /// is another person's private conversation; anything else as what the schedule recorded.
    /// </summary>
    private static string? LastOutcome(BotSchedule schedule, RunStatus? lastRunStatus) =>
        (schedule.LastOutcome, lastRunStatus) switch
        {
            (ScheduleOutcome.Started, { } status) => status.ToWireName(),
            ({ } outcome, _) => Words.Of(outcome),
            _ => null,
        };

    private static ModelSettings? Read(ModelSettingsBody body) =>
        Words.Read<WebSearchMode>(body.WebSearch) is { } webSearch
            ? new ModelSettings
            {
                Temperature = body.Temperature,
                MaxOutputTokens = body.MaxOutputTokens,
                ReasoningEffort = string.IsNullOrWhiteSpace(body.ReasoningEffort) ? null : body.ReasoningEffort.Trim(),
                WebSearch = webSearch,
                StructuredOutput = body.StructuredOutput,
                Fallbacks = [.. (body.Fallbacks ?? []).Select(fallback => new ModelFallback(fallback.ConnectionId, fallback.Model))],
                UseSpaceFallbacks = body.UseSpaceFallbacks,
            }
            : null;

    /// <summary>
    /// A client of an earlier release may still post <c>none</c>, <c>truncation</c> or <c>tool_results</c>. Each is taken
    /// as the nearest strategy left, so saving from an older screen never fails over a word that used to be valid.
    /// </summary>
    private static VoiceChoiceBody? ToBody(VoiceChoice? choice) =>
        choice is null ? null : new(choice.ConnectionId, choice.Model, choice.Voice);

    // Both slots left to the space is no voice of the bot's own. A voice of only white space is the model's first.
    private static BotVoice? Read(BotVoiceBody body) =>
        body is { Speak: null, Live: null } ? null : new BotVoice { Speak = Read(body.Speak), Live = Read(body.Live) };

    private static VoiceChoice? Read(VoiceChoiceBody? body) =>
        body is null
            ? null
            : new(body.ConnectionId, body.Model?.Trim() ?? string.Empty, string.IsNullOrWhiteSpace(body.Voice) ? null : body.Voice.Trim());

    private static MemorySettings? Read(MemorySettingsBody body) =>
        CompactionStrategyJson.IsKnown(body.Compaction)
            ? new MemorySettings
            {
                Enabled = body.Enabled,
                Compaction = CompactionStrategyJson.Read(body.Compaction),
                CompactAtTokens = body.CompactAtTokens,
                CompactAtPercent = body.CompactAtPercent,
                KeepRecentMessages = body.KeepRecentMessages,
                MaxNoteCharacters = body.MaxNoteCharacters,
                MaxNotesCharacters = body.MaxNotesCharacters,
            }
            : null;

    private static SandboxSettings? Read(SandboxSettingsBody body) =>
        Words.Read<NetworkAccess>(body.Network) is { } network
            ? new SandboxSettings
            {
                Network = network,
                AllowedHosts = body.AllowedHosts ?? [],
                IdleTimeoutMinutes = body.IdleTimeoutMinutes,
                Desktop = body.Desktop,
                ScreenReader = body.ScreenReader is { } reader ? new ScreenReader(reader.ModelConnectionId, reader.Model ?? string.Empty) : null,
                Size = string.IsNullOrWhiteSpace(body.Size) ? null : body.Size.Trim(),
                Cpu = body.Cpu,
                MemoryMb = body.MemoryMb,
            }
            : null;

    #endregion
}
