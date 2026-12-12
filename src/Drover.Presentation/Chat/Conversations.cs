namespace Drover.Ui.Chat;

/// <summary>
/// Turns what the client holds about a thread and its run into what the conversation shows.
/// </summary>
public static class Conversations
{
    #region Private Fields

    private const string PersonRole = "user";

    private const string BotRole = "assistant";

    private const string TextKind = "text";

    private const string ReasoningKind = "reasoning";

    private const string SourceKind = "source";

    private const string ToolCallKind = "tool_call";

    private const string ToolResultKind = "tool_result";

    private const string ImageKind = "image";

    private const string FileKind = "file";

    private const string HandoffKind = "handoff";

    private const string CallBodyKind = "call_body";

    #endregion

    #region Public Methods

    /// <summary>
    /// The messages a person reads: what they wrote and what the bot said, including the reply still arriving, and
    /// after the bot's words the tool calls it made with them. <paramref name="tools"/> are the calls this screen
    /// knows from the thread's past runs and from <paramref name="run"/>, the run being watched; a call the stored
    /// messages do not have yet (the bot has not finished the reply that makes it) is shown after that run's newest
    /// message. A call the screen has no events for is shown as the stored messages tell it. A message's files are
    /// shown at the address <paramref name="fileAddress"/> gives each; without one, they are left out. With a
    /// <paramref name="handover"/>, a call that handed work to another bot is shown as that work, with the other bot's
    /// own activity inside it; without one, as any other call. What a finished reply used is offered only to a
    /// <paramref name="reader"/> the server will answer; without one, nowhere.
    /// </summary>
    public static IReadOnlyList<ChatMessage> ToChatMessages(
        this IEnumerable<MessageView> messages,
        IReadOnlyDictionary<Guid, ToolCallView>? tools = null,
        RunView? run = null,
        Func<Guid, string>? fileAddress = null,
        Handover? handover = null,
        UsageReader? reader = null,
        CardReader? cardReader = null)
    {
        List<MessageView> shown = [];
        Dictionary<Guid, PartView> results = [];
        HashSet<Guid> placed = [];

        foreach (var message in messages)
        {
            if (message.Role is PersonRole or BotRole)
            {
                shown.Add(message);
            }

            foreach (var part in message.Parts)
            {
                if (part.ToolCallId is not { } callId)
                {
                    continue;
                }

                if (part.Kind is ToolResultKind)
                {
                    results[callId] = part;
                }
                else if (part.Kind is ToolCallKind)
                {
                    placed.Add(callId);
                }
            }
        }
        List<ToolCallView> unplaced = [.. (run?.ToolCalls ?? []).Where(tool => !placed.Contains(tool.ToolCallId))];
        var host = run?.Messages.LastOrDefault(message => message.Role is BotRole)?.Id;

        List<ChatMessage> conversation = [];
        Dictionary<string, MessageView> byKey = new(shown.Count, StringComparer.Ordinal);
        var hasVersions = false;

        foreach (var message in shown)
        {
            var canOpenTargetChat = reader is not null && message.RunPrincipalUserId == reader.UserId;
            List<ToolCard> cards =
            [
                .. CardsOf(
                    message,
                    tools,
                    results,
                    handover,
                    canOpenTargetChat),
            ];
            var at = message.At;

            if (message.Id == host)
            {
                at ??= unplaced.Select(tool => tool.RequestedAt).Min();
                cards.AddRange(unplaced.Select(tool =>
                    tool.ToCard().Handed(tool, null, handover, canOpenTargetChat)));
                unplaced.Clear();
            }

            var key = message.Id.ToString();
            byKey[key] = message;
            if (message.Versions is not null)
            {
                hasVersions = true;
            }

            var owned = reader is null
                || (message.Role is PersonRole ? message.AuthorUserId == reader.UserId : message.RunPrincipalUserId == reader.UserId);
            var entry = ToChatMessage(message, key, cards, fileAddress, at, RunOf(message, run), owned);
            if (entry is not { Text.Length: 0, Tools.Count: 0, Files.Count: 0, Reasoning: null, Sources.Count: 0 })
            {
                conversation.Add(entry);
            }
        }

        MarkReplyEnds(conversation, run, entry => reader?.MayRead(byKey.GetValueOrDefault(entry.Key)?.RunPrincipalUserId) ?? false);

        AddUnplaced(conversation, unplaced, run, handover);
        var applyQuotes = CardQuotes.Apply(conversation, byKey);
        CardStates.Apply(conversation, byKey, cardReader);
        applyQuotes();
        if (hasVersions)
        {
            PlaceVersions(conversation, shown);
        }

        ReplyQuotes.Apply(conversation, shown, cardReader?.UserId);
        return LeadToRuns(conversation, byKey);
    }

    /// <summary>
    /// The conversation with a new version offered where it may be asked for: the person may edit their last message
    /// and ask for another reply to it, at the reply's last words, while nothing works on the conversation and
    /// nothing waits to be sent. While something does, the versions shown cannot be switched either.
    /// </summary>
    public static IReadOnlyList<ChatMessage> OfferingVersions(this IReadOnlyList<ChatMessage> conversation, bool idle)
    {
        var lastAsked = -1;
        var lastReply = -1;
        var hasPending = false;
        Dictionary<Guid, int> endsRun = [];

        for (var index = 0; index < conversation.Count; index++)
        {
            var message = conversation[index];
            if (message.Pending)
            {
                hasPending = true;
            }

            if (message is { FromPerson: true, Pending: false })
            {
                lastAsked = index;
            }
            else if (!message.FromPerson)
            {
                if (message is { Streaming: false, Text.Length: > 0 })
                {
                    lastReply = index;
                }

                if (message.RunId is { } runId)
                {
                    endsRun[runId] = index;
                }
            }
        }

        var free = idle && !hasPending;
        var sawPerson = false;
        List<ChatMessage> offered = [];
        offered.EnsureCapacity(conversation.Count);

        for (var index = 0; index < conversation.Count; index++)
        {
            var message = conversation[index];
            var stored = Guid.TryParse(message.Key, out _);
            var endsReply = !message.FromPerson && (message.RunId is not { } runId || !endsRun.TryGetValue(runId, out var last) || last == index);
            var mayEdit = free && index == lastAsked && stored;
            var mayRegenerate = free && index == lastReply && index > lastAsked && lastAsked >= 0 && stored;
            var mayResend = free && message is { FromPerson: true, Pending: false, Owned: true } && stored;
            var mayAnother = free && message is { FromPerson: false, Streaming: false, Text.Length: > 0, Owned: true } && stored && sawPerson;
            var mayChangeText = message.Owned && stored && message.Text.Length > 0
                && (message.FromPerson ? message.Pending : free && endsReply && !message.Streaming && !message.UnusableToolRequest);
            var mayDelete = message.Owned && stored && !message.Streaming && (message.Pending || free);
            var versions = message.Versions is { } existing && existing.Enabled != free ? existing with { Enabled = free } : message.Versions;
            var unchanged = message.MayEdit == mayEdit
                && message.MayRegenerate == mayRegenerate
                && message.MayResend == mayResend
                && message.MayAnother == mayAnother
                && message.MayChangeText == mayChangeText
                && message.MayDelete == mayDelete
                && ReferenceEquals(message.Versions, versions);
            offered.Add(unchanged
                ? message
                : message with
                {
                    MayEdit = mayEdit,
                    MayRegenerate = mayRegenerate,
                    MayResend = mayResend,
                    MayAnother = mayAnother,
                    MayChangeText = mayChangeText,
                    MayDelete = mayDelete,
                    Versions = versions,
                });

            if (message.FromPerson)
            {
                sawPerson = true;
            }
        }

        return offered;
    }

    /// <summary>Every tool call the conversation shows.</summary>
    public static IEnumerable<ToolCard> AllTools(this IEnumerable<ChatMessage> messages) =>
        messages.SelectMany(message => message.Tools);

    /// <summary>
    /// Every tool call the conversation shows, with the bot that made it: <paramref name="botName"/>'s own, and inside
    /// work it handed over, the calls of the bot that took it, at every depth shown.
    /// </summary>
    public static IEnumerable<(ToolCard Card, string BotName)> AllTools(this IEnumerable<ChatMessage> messages, string botName) =>
        messages.SelectMany(message => message.Tools).SelectMany(card => card.Delegation is { } work
            ? work.Work.AllTools(work.ChildName).Prepend((card, botName))
            : [(card, botName)]);

    /// <summary>
    /// True while the bot works on what it says next: none of its words have arrived yet, no tool of its is under way,
    /// and it is not waiting for a person.
    /// </summary>
    public static bool IsThinking(this RunView run) =>
        run.IsActive
        && run.Status is not "waiting"
        && !run.Messages.Any(message => message.IsStreaming && Words(message).Length > 0)
        && !run.ToolCalls.Any(tool => tool.State is "requested" or "approved" or "running");

    /// <summary>
    /// The bots a run has handed work to, at any depth, and where that work stands. For a bot with several pieces, work
    /// it is working on wins over work waiting for a person, which wins over work that came back. Work whose run ended
    /// without reporting back counts as come back: nothing is out any more.
    /// </summary>
    public static ImmutableDictionary<Guid, Handoff> Handoffs(this RunView run) =>
        Delegations(run)
            .GroupBy(work => work.ChildBotId)
            .ToImmutableDictionary(group => group.Key, group => group.Min(StateOf));

    /// <summary>Something the person should know about a run that is not a failure.</summary>
    public static string? Notice(this RunView run) => run.Status switch
    {
        "cancelled" => "You stopped this reply.",
        "waiting" when run.Reason is not ("awaiting_approval" or "awaiting_takeover") =>
            "The bot is waiting for an answer this screen cannot ask for yet. Stop the reply to carry on.",
        _ => null,
    };

    #endregion

    #region Private Methods

    private static ChatMessage ToChatMessage(
        MessageView message,
        string key,
        List<ToolCard> cards,
        Func<Guid, string>? fileAddress,
        DateTimeOffset? at,
        Guid? runId,
        bool owned)
    {
        var fromPerson = message.Role is PersonRole;
        var words = Words(message);
        List<SharedFile> files = fileAddress is null
            ? []
            :
            [
                .. message.Parts
                    .Where(part => part.Kind is ImageKind or FileKind && part.File is not null)
                    .Select(part => FileWords.Shared(part.File!, fileAddress(part.File!.Id), fromBot: !fromPerson)),
            ];
        List<SourceLink> sources = fromPerson ? [] : [.. Sources(message)];
        var unusableToolRequest = !fromPerson
            && !message.IsStreaming
            && cards.Count == 0
            && files.Count == 0
            && sources.Count == 0
            && UnusableToolRequests.IsUnusableRequest(words);

        var shown = new ChatMessage(key, fromPerson, words, message.IsStreaming, message.IsPending)
        {
            At = at,
            RunId = runId,
            Owned = owned,
            SentBy = SentBy(message),
            ReceivedWithCall = message.Parts.FirstOrDefault(part => part.Kind is CallBodyKind)?.Text,
            MayReply = message.Position is not null && !message.IsStreaming && !message.IsPending && !message.Withheld,
            Reasoning = fromPerson ? null : Reasoning(message),
            Model = fromPerson ? null : message.Model,
            Edited = message.Edited,
            Withheld = message.Withheld,
            UnusableToolRequest = unusableToolRequest,
        };
        if (message.Reactions.Count > 0)
        {
            shown = shown with { Reactions = message.Reactions };
        }

        if (files.Count > 0)
        {
            shown = shown with { Files = files };
        }

        if (sources.Count > 0)
        {
            shown = shown with { Sources = sources };
        }

        return cards.Count == 0 ? shown : shown with { Tools = cards };
    }

    // Reasoning parts next to each other are pieces of one thought, which a reply saved before they were stored whole
    // can still hold one by one, so they read as one text. Reasoning on either side of anything else is two thoughts.
    private static string? Reasoning(MessageView message)
    {
        List<string> thoughts = [];
        var piecing = false;
        foreach (var part in message.Parts)
        {
            if (part.Kind is not ReasoningKind)
            {
                piecing = false;
                continue;
            }

            if (piecing)
            {
                thoughts[^1] = $"{thoughts[^1]}{part.Text}";
            }
            else
            {
                thoughts.Add(part.Text ?? string.Empty);
                piecing = true;
            }
        }

        List<string> shown = [.. thoughts.Where(thought => !string.IsNullOrWhiteSpace(thought))];
        return shown.Count > 0 ? string.Join("\n\n", shown) : null;
    }

    // A source cited twice is shown once, and one that is not a web address is not shown at all.
    private static IEnumerable<SourceLink> Sources(MessageView message) =>
        message.Parts
            .Where(part => part.Kind is SourceKind)
            .Select(part => SourceLink.From(part.Url, part.Text))
            .OfType<SourceLink>()
            .DistinctBy(source => source.Address);

    // A person's message switches between its own versions. A reply's versions are the first messages of each reply
    // to the same message, so the switch stands at the end of the reply shown: its last words, or its last message.
    private static void PlaceVersions(List<ChatMessage> conversation, List<MessageView> shown)
    {
        Dictionary<string, int> indexByKey = new(conversation.Count, StringComparer.Ordinal);
        for (var i = 0; i < conversation.Count; i++)
        {
            indexByKey[conversation[i].Key] = i;
        }

        for (var index = 0; index < shown.Count; index++)
        {
            if (shown[index] is not { Versions: { } versions } message || VersionSwitch.For(message.Id, versions) is not { } place)
            {
                continue;
            }

            var at = message.Role is PersonRole
                ? indexByKey.TryGetValue(message.Id.ToString(), out var found) ? found : -1
                : EndOfReply(conversation, indexByKey, shown, index);

            if (at >= 0)
            {
                conversation[at] = conversation[at] with { Versions = place };
            }
        }
    }

    private static int EndOfReply(List<ChatMessage> conversation, Dictionary<string, int> indexByKey, List<MessageView> shown, int start)
    {
        var lastWords = -1;
        var lastAny = -1;
        for (var i = start; i < shown.Count && shown[i].Role is BotRole; i++)
        {
            if (!indexByKey.TryGetValue(shown[i].Id.ToString(), out var at))
            {
                continue;
            }

            if (at > lastAny)
            {
                lastAny = at;
            }

            if (conversation[at].Text.Length > 0 && at > lastWords)
            {
                lastWords = at;
            }
        }

        return lastWords >= 0 ? lastWords : lastAny;
    }

    // Each run is reached from its last reply that has words, so a run of many steps is offered once, at its end.
    private static List<ChatMessage> LeadToRuns(List<ChatMessage> conversation, Dictionary<string, MessageView> byKey)
    {
        HashSet<Guid> offered = [];
        for (var index = conversation.Count - 1; index >= 0; index--)
        {
            if (conversation[index] is { FromPerson: false, Text.Length: > 0 } reply
                && byKey.TryGetValue(reply.Key, out var source)
                && source.RunId is { } runId
                && offered.Add(runId))
            {
                conversation[index] = reply with { ActivityRunId = runId };
            }
        }

        return conversation;
    }

    /// <summary>Who sent a message the person did not type: the routine, by its time, or one removed since.</summary>
    private static string? SentBy(MessageView message) => message switch
    {
        { ScheduleId: null } => null,
        { ScheduleCron: "" } => $"Sent by the routine '{RoutineWords.CalledSentence}'",
        { ScheduleCron: { } cron } => $"Sent by the routine '{RoutineWords.Describe(cron) ?? cron}'",
        _ => "Sent by a routine that has since been removed",
    };

    // A call part without an id cannot be followed, so it is left out. A handoff part is a card of its own.
    private static IEnumerable<ToolCard> CardsOf(
        MessageView message,
        IReadOnlyDictionary<Guid, ToolCallView>? tools,
        Dictionary<Guid, PartView> results,
        Handover? handover,
        bool canOpenTargetChat)
    {
        foreach (var part in message.Parts)
        {
            switch (part)
            {
                case { Kind: ToolCallKind, ToolCallId: { } callId }:
                    var result = results.GetValueOrDefault(callId);
                    var call = tools?.GetValueOrDefault(callId) ?? ToolCards.FromParts(part, result);
                    yield return call.ToCard(result).Handed(call, result, handover, canOpenTargetChat);
                    break;
                case { Kind: HandoffKind, Handoff: { } handoff }:
                    yield return ToHandoffCard(handoff, handover);
                    break;
            }
        }
    }

    private static ToolCard ToHandoffCard(HandoffPartResponse handoff, Handover? handover)
    {
        var childName = handover is { } known && handoff.ToBotId == known.BotId
            ? known.BotName
            : handover?.NameOf(handoff.ToBotId) ?? "This bot";
        var phase = HandoffPhase(handoff.Outcome);
        var item = new DelegationItem(
            handoff.ChildRunId,
            handoff.FromBotName,
            handoff.ToBotId,
            childName,
            handoff.Task,
            phase,
            handoff.Answer,
            DelegationRefusal.None,
            handover?.WorkAddress?.Invoke(handoff.ToBotId, handoff.DelegationThreadId),
            0)
        {
            IsNote = true,
            AnswerCut = handoff.AnswerCut,
        };
        return new ToolCard(
            handoff.ChildRunId,
            phase switch
            {
                DelegationPhase.Done => ToolPhase.Done,
                DelegationPhase.Failed => ToolPhase.Failed,
                DelegationPhase.WaitingForYou => ToolPhase.WaitingForYou,
                _ => ToolPhase.Stopped,
            },
            "Handoff",
            "handoff",
            handoff.Task,
            string.Empty,
            false,
            handoff.Answer,
            null,
            [])
        {
            Tool = "handoff",
            Delegation = item,
        };
    }

    private static DelegationPhase HandoffPhase(string outcome) => outcome switch
    {
        "done" => DelegationPhase.Done,
        "failed" => DelegationPhase.Failed,
        "waiting" => DelegationPhase.WaitingForYou,
        _ => DelegationPhase.Cancelled,
    };

    private static Guid? RunOf(MessageView message, RunView? run) => message switch
    {
        { Role: PersonRole } => null,
        { RunId: { } runId } => runId,
        _ when run is not null && run.Messages.Any(own => own.Id == message.Id) => run.RunId,
        _ => null,
    };

    // A reply finishes at its last words, once the run that wrote them has finished: there its footer stands, for
    // everyone who sees it. What the reply used is offered there only to someone who may read it.
    private static void MarkReplyEnds(List<ChatMessage> conversation, RunView? run, Func<ChatMessage, bool> readable)
    {
        var activeRunId = run is { IsActive: true } ? run.RunId : (Guid?)null;
        HashSet<Guid> marked = [];

        for (var index = conversation.Count - 1; index >= 0; index--)
        {
            var entry = conversation[index];
            if (entry is not { FromPerson: false, RunId: { } runId } || runId == activeRunId || !marked.Add(runId))
            {
                continue;
            }

            conversation[index] = entry with { FinishesReply = true, EndsReply = readable(entry) };
        }
    }

    // Calls of the run whose reply has no message on screen yet go after the last message that is no longer pending,
    // where the reply will appear.
    private static void AddUnplaced(List<ChatMessage> conversation, List<ToolCallView> unplaced, RunView? run, Handover? handover)
    {
        if (unplaced.Count == 0 || run is null)
        {
            return;
        }

        var at = conversation.FindLastIndex(message => !message.Pending) + 1;
        var turn = new ChatMessage($"tools-{run.RunId}", false, string.Empty)
        {
            At = unplaced.Select(tool => tool.RequestedAt).Min(),
            Tools = [.. unplaced.Select(tool => tool.ToCard().Handed(tool, null, handover, false))],
        };
        conversation.Insert(at, turn);
    }

    #endregion

    #region Handed Work

    // A call that handed work over is shown as that work once the server began it, or as the refusal when it would
    // not. Before either (it waits for the person's approval, or they declined), it is a call like any other.
    private static ToolCard Handed(
        this ToolCard card,
        ToolCallView call,
        PartView? result,
        Handover? handover,
        bool canOpenTargetChat)
    {
        if (handover is null || call.ToolName is not ("delegate" or "message_bot"))
        {
            return card;
        }

        var arguments = JsonElement.Parse(call.Arguments);
        var childId = Guid.TryParse(Text(arguments, "bot_id"), out var id) ? id : Guid.Empty;
        var child = call.Delegation?.ChildBotId ?? childId;
        var childName = handover.NameOf(child);
        var task = Text(arguments, "task") ?? string.Empty;
        var refusal = call.Delegation is null && call.State is not "denied" && (call.IsError || call.State is "refused" || result?.IsError is true)
            ? DelegationWords.RefusalIn(call.Preview) ?? DelegationWords.RefusalIn(result?.Result)
            : null;

        if (call.Delegation is null && refusal is null)
        {
            return card with { Facts = [new("Bot", childName), new("Task", task)] };
        }

        var refusalLimit = refusal is DelegationRefusal.TooManyHandoffs
            ? DelegationWords.RefusalLimitIn(call.Preview) ?? DelegationWords.RefusalLimitIn(result?.Result)
            : null;
        var limitsHref = refusal is DelegationRefusal.TooManyHandoffs && handover.BotId != Guid.Empty
            ? handover.LimitsAddress?.Invoke(handover.BotId)
            : null;

        var item = new DelegationItem(
            call.ToolCallId,
            handover.BotName,
            child,
            childName,
            task,
            refusal is null ? PhaseOf(call) : DelegationPhase.Refused,
            call.Delegation is { Outcome: "completed", Answer: { } answer } ? answer : null,
            refusal ?? DelegationRefusal.None,
            call.Delegation is { ChildThreadId: { } thread } ? handover.WorkAddress?.Invoke(child, thread) : null,
            handover.Depth)
        {
            RefusalLimit = refusalLimit,
            LimitsHref = limitsHref,
            ChildPicture = handover.PictureOf(child),
            ChildSheetAddress = handover.SheetPictureOf(child),
            ChildSheet = handover.SheetOf(child),
            ChatHref = canOpenTargetChat && call.Delegation is { HandoffMessageId: { } note }
                ? handover.HandoffAddress?.Invoke(child, note)
                : null,
        };
        return card with { Delegation = Answered(item with { Work = WorkOf(call.Delegation, handover.Below(childName, child)) }) };
    }

    // The answer a parent was given is the child's last reply, cut to its start. Where the work shows that reply, it is
    // shown once, whole, as the answer.
    private static DelegationItem Answered(DelegationItem item) =>
        item is { Answer: { Length: > 0 } answer, Work: [.., { FromPerson: false, Tools.Count: 0, UnusableToolRequest: false } last] }
        && last.Text.StartsWith(answer.Trim(), StringComparison.Ordinal)
            ? item with { Answer = last.Text, Work = [.. item.Work.Take(item.Work.Count - 1)] }
            : item;

    private static DelegationPhase PhaseOf(ToolCallView call) => call.Delegation switch
    {
        { Outcome: "completed" } => DelegationPhase.Done,
        { Outcome: "failed" } => DelegationPhase.Failed,
        { Outcome: not null } => DelegationPhase.Cancelled,
        _ when !call.IsOpen => DelegationPhase.Cancelled,
        { Child: var child } when Waits(child) => DelegationPhase.WaitingForYou,
        _ => DelegationPhase.Working,
    };

    private static IEnumerable<DelegationView> Delegations(RunView run) =>
        run.ToolCalls
            .Select(tool => tool.Delegation)
            .OfType<DelegationView>()
            .SelectMany(work => Delegations(work.Child).Prepend(work));

    private static Handoff StateOf(DelegationView work) => work switch
    {
        { IsOut: false } or { Child.IsActive: false } => Handoff.Returned,
        _ when Waits(work.Child) => Handoff.Waiting,
        _ => Handoff.Working,
    };

    // A child waits for a person when a call of its, or of a bot it handed work to, does.
    private static bool Waits(RunView run) =>
        run.Status is "waiting" || run.ToolCalls.Any(tool => tool.State is "awaiting_approval" || (tool.Delegation is { } work && Waits(work.Child)));

    // The child's own words and calls, shown as the conversation shows a bot's. Past the deepest level shown, the card
    // links to the child's side instead.
    private static IReadOnlyList<ChatMessage> WorkOf(DelegationView? work, Handover below) =>
        work is null || below.Depth > DelegationWords.DeepestShown
            ? []
            : ChatTimeline.Merge([], work.Child)
                .ToChatMessages(work.Child.ToolCalls.ToImmutableDictionary(tool => tool.ToolCallId), work.Child, handover: below);

    private static string? Text(JsonElement values, string name) =>
        values.ValueKind is JsonValueKind.Object && values.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.String
            ? value.GetString()
            : null;

    // A handoff note also carries plain words for clients that do not know the part. This app draws the card instead,
    // so those words never become a second bubble.
    //
    // A provider can hand one run of words over in pieces: a reply that cites the web is cut wherever a source is
    // named. Pieces with nothing but sources, pictures or files between them are one text and join exactly as they came,
    // so a sentence is never broken after its first word. A thought or tool can interrupt a token too.
    // Keep the paragraph break between complete sentences and preserve fragments exactly.
    private static string Words(MessageView message)
    {
        if (message.Parts.Any(part => part.Kind is HandoffKind))
        {
            return string.Empty;
        }

        StringBuilder words = new();
        var apart = false;
        foreach (var part in message.Parts)
        {
            if (part.Kind is ReasoningKind or ToolCallKind or ToolResultKind)
            {
                apart = true;
                continue;
            }

            if (part.Kind is not TextKind || string.IsNullOrEmpty(part.Text))
            {
                continue;
            }

            if (apart && words.Length > 0 && EndsSentence(words))
            {
                if (string.IsNullOrWhiteSpace(part.Text))
                {
                    continue;
                }

                if (char.IsUpper(part.Text[0]))
                {
                    TrimEnd(words).Append("\n\n");
                }
            }

            apart = false;
            words.Append(part.Text);
        }

        return string.IsNullOrWhiteSpace(words.ToString()) ? string.Empty : words.ToString();
    }

    private static bool EndsSentence(StringBuilder words)
    {
        for (var index = words.Length - 1; index >= 0; index--)
        {
            if (!char.IsWhiteSpace(words[index]))
            {
                return words[index] is '.' or '!' or '?' or '。' or '！' or '？';
            }
        }

        return false;
    }

    private static StringBuilder TrimEnd(StringBuilder words)
    {
        while (words.Length > 0 && char.IsWhiteSpace(words[^1]))
        {
            words.Length--;
        }

        return words;
    }

    #endregion
}
