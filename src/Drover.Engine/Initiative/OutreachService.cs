namespace Drover.Engine.Initiative;

/// <summary>
/// What a transaction posted to a person's main conversation, for the caller to announce once it has committed: tell the
/// person's open views the conversation changed, and wake their devices when <see cref="Push"/> is set. The posted
/// message itself is in the conversation; this says where to look and never what it says.
/// </summary>
public sealed record OutreachDelivery(Guid SpaceId, Guid UserId, Guid BotId, Guid? ThreadId, bool Push);


/// <summary>
/// A bot reaching out to a person first. A planning pass's answer becomes outreach rows, each held until its time and
/// then posted in the person's main conversation with the bot as a message marked as the bot's own initiative, with a
/// push through the person's usual channels. Everything here runs in the person's own tenant scope, as them.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item>Nothing is said that the person switched off (a kind, or a topic they muted), that was said in the last seven
/// days, or that they put down and has not changed since.</item>
/// <item>Quiet hours hold every push, and the messages of kind heads-up and prep, until they end. A time in the future
/// holds a message until then.</item>
/// <item>A pass that holds a draft posts a message about its pending tool call, with a link to the conversation.
/// The call is answered through the same approval flow from either conversation.</item>
/// <item>A message made from what a tainted pass read is stored as tainted, and a run that reads it is tainted too.</item>
/// </list>
/// </remarks>
public sealed class OutreachService(
    OutreachRepository outreach,
    InitiativeRepository initiatives,
    BotRepository bots,
    AccountRepository accounts,
    ThreadRepository threads,
    MessageRepository messages,
    ToolCallRepository toolCalls,
    MemoryRepository memory,
    PolicyService policies,
    TimeProvider time,
    ILogger<OutreachService> logger)
{
    #region Private Fields

    /// <summary>How long what was said blocks the same thing from being said again.</summary>
    private static readonly TimeSpan sayAgainAfter = TimeSpan.FromDays(7);

    /// <summary>The most drafts one waiting pass is announced for. Each is a card the person has to answer.</summary>
    private const int MostDrafts = 5;

    private const int MostBriefLines = 5;

    private const int TopicLength = 100;

    private const string ToolCallRef = "tool-call:";

    private const string WaitingDraftSuffix = " It waits for your approval, and nothing is sent until you approve it.";

    #endregion

    #region Public Methods

    /// <summary>
    /// A planning pass ended or began to wait, in this transaction. A pass that completed gives its candidates and, when
    /// it was the brief, the brief. A pass that waits on an approval gives a message about the draft, with a link to it.
    /// A pass's own conversation is hidden again once it is over, and shown only while it holds an approval.
    /// </summary>
    public async Task<OutreachDelivery?> PassEnded(Run run, ChatThread pass, bool tainted, CancellationToken cancellationToken)
    {
        var now = time.GetUtcNow();

        if (await initiatives.LockSettings(run.BotId, run.PrincipalUserId, cancellationToken) is not { } settings
            || await bots.FindBot(run.BotId, cancellationToken) is not { } bot)
        {
            pass.ArchivedAt ??= now;
            return null;
        }

        var open = await outreach.ListOpen(bot.Id, settings.AudienceUserId, cancellationToken);

        if (run.Status is RunStatus.Waiting)
        {
            await HoldDrafts(run, pass, tainted, settings, bot, open, now, cancellationToken);
        }
        else
        {
            pass.ArchivedAt ??= now;

            if (run.Status is RunStatus.Completed)
            {
                await Receive(run, pass, tainted, settings, bot, open, now, cancellationToken);
            }
        }

        return await Settle(settings, bot, open, now, cancellationToken);
    }

    /// <summary>
    /// Posts what has come due for one claimed person, in their own scope. Nothing goes to a person who has turned
    /// initiative off or paused; what waits for them is kept and goes when they come back.
    /// </summary>
    public async Task<OutreachDelivery?> DeliverDue(Guid botId, Guid userId, CancellationToken cancellationToken)
    {
        if (await initiatives.LockSettings(botId, userId, cancellationToken) is not { } settings
            || await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return null;
        }

        var open = await outreach.ListOpen(bot.Id, userId, cancellationToken);
        return await Settle(settings, bot, open, time.GetUtcNow(), cancellationToken);
    }

    /// <summary>The person's answers to what the bot sent, as one sentence of counts for the next pass, or null before any.</summary>
    public async Task<string?> FeedbackWords(Guid botId, Guid userId, CancellationToken cancellationToken)
    {
        var counts = await outreach.CountFeedback(botId, userId, cancellationToken);

        return counts.Count == 0
            ? null
            : string.Join(
                "; ",
                counts.OrderBy(count => count.Kind).Select(count =>
                    $"{KindWords(count.Kind)}: {count.Useful} useful, {count.LessOfThis} less of this"));
    }

    /// <summary>
    /// Records what the person said about an outreach message: useful, less of this, or nothing again. Null when the
    /// message is not outreach for them.
    /// </summary>
    public async Task<OutreachItem?> GiveFeedback(Guid threadId, Guid messageId, OutreachFeedback? feedback, CancellationToken cancellationToken)
    {
        if (await Find(threadId, messageId, cancellationToken) is not { } item)
        {
            return null;
        }

        item.Feedback = feedback;
        return item;
    }

    /// <summary>
    /// The person put an outreach message down. It is not raised again until its words change. With
    /// <paramref name="stopReminding"/> its topic joins the person's muted topics, so nothing about it is raised again.
    /// </summary>
    public async Task<OutreachItem?> Dismiss(Guid threadId, Guid messageId, bool stopReminding, CancellationToken cancellationToken)
    {
        if (await Find(threadId, messageId, cancellationToken) is not { } item)
        {
            return null;
        }

        if (item.State is not OutreachState.Dismissed)
        {
            item.State = OutreachState.Dismissed;
            item.DismissedAt = time.GetUtcNow();
        }

        if (stopReminding
            && await initiatives.LockSettings(item.BotId, item.AudienceUserId, cancellationToken) is { } settings
            && Topic(item) is var topic
            && !settings.MutedTopics.Contains(topic, StringComparer.OrdinalIgnoreCase))
        {
            settings.MutedTopics = [.. settings.MutedTopics, topic];
            settings.UpdatedAt = time.GetUtcNow();
        }

        return item;
    }

    /// <summary>The outreach behind a message of the thread, or null when the message is not outreach for this person.</summary>
    private async Task<OutreachItem?> Find(Guid threadId, Guid messageId, CancellationToken cancellationToken) =>
        await messages.FindMessage(messageId, cancellationToken) is { } message && message.ThreadId == threadId
            ? await outreach.FindForMessage(messageId, cancellationToken)
            : null;

    /// <summary>What the person's outreach message stands at, by message id, for the messages of one list.</summary>
    public async Task<Dictionary<Guid, OutreachResponse>> ListForMessages(
        IReadOnlyCollection<Guid> messageIds, CancellationToken cancellationToken)
    {
        var items = await outreach.ListForMessages(messageIds, cancellationToken);
        var ids = items.Values.Select(DraftCallId).OfType<Guid>().Distinct().ToArray();
        if (ids.Length == 0)
        {
            return items.ToDictionary(pair => pair.Key, pair => pair.Value.ToResponse());
        }

        var calls = (await toolCalls.ListToolCalls(ids, cancellationToken)).ToDictionary(call => call.Id);
        return items.ToDictionary(pair => pair.Key, pair =>
        {
            var item = pair.Value;
            var approval = DraftCallId(item) is { } id ? DraftApproval(item, id, calls.GetValueOrDefault(id)) : null;
            return item.ToResponse() with { Approval = approval };
        });
    }

    /// <summary>Earlier approval messages embedded the pending state in their text. The approval now supplies it.</summary>
    public static IReadOnlyList<MessagePartResponse> DraftWords(IReadOnlyList<MessagePartResponse> parts) =>
        [.. parts.Select(part => part.Text is { } message && message.EndsWith(WaitingDraftSuffix, StringComparison.Ordinal)
            ? part with { Text = message[..^WaitingDraftSuffix.Length] }
            : part)];

    /// <summary>Whether a message names a topic the person muted: the topic is its reference, or is in its words.</summary>
    public static bool IsMuted(BotInitiative settings, string text, string? reference) =>
        settings.MutedTopics.Any(topic =>
            string.Equals(topic, reference, StringComparison.OrdinalIgnoreCase)
            || text.Contains(topic, StringComparison.OrdinalIgnoreCase));

    #endregion

    #region What A Pass Said

    private async Task Receive(
        Run run,
        ChatThread pass,
        bool tainted,
        BotInitiative settings,
        Bot bot,
        List<OutreachItem> open,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        var reply = await messages.FindFinalReplyForRun(pass.Id, run.Id, cancellationToken);
        var answer = reply is null ? null : string.Join("\n", reply.Parts.OfType<TextPart>().Select(part => part.Text));

        var candidates = InitiativePass.ReadCandidates(answer);
        var recent = candidates.Any(candidate => candidate.Kind == OutreachKind.OpenLoop)
            ? await outreach.RecentLoopReferences(bot.Id, settings.AudienceUserId, now.AddHours(-1), cancellationToken)
            : [];

        foreach (var candidate in candidates)
        {
            if (Wanted(settings, candidate) && !RepeatsLoop(candidate, recent, open, now))
            {
                await Queue(settings, bot, open, new(candidate.Kind, candidate.Text, candidate.Ref, candidate.When, tainted, run.Id, null), now, cancellationToken);
            }
        }

        if (await StartedForBrief(run, cancellationToken))
        {
            await Brief(run, tainted, InitiativePass.ReadBrief(answer), settings, bot, open, now, cancellationToken);
        }
    }

    private static bool RepeatsLoop(
        OutreachCandidate candidate,
        IReadOnlyList<LoopReference> recent,
        List<OutreachItem> open,
        DateTimeOffset now)
    {
        if (candidate.Kind != OutreachKind.OpenLoop || candidate.Ref is not { Length: > 0 } reference)
        {
            return false;
        }

        var due = candidate.When is { } at && at > now ? at : now;
        return recent.Any(item => item.SentAt > due.AddHours(-1)
                && string.Equals(item.Reference, reference, StringComparison.OrdinalIgnoreCase))
            || open.Exists(item => item is { Kind: OutreachKind.OpenLoop, State: OutreachState.Held, SendAt: { } held }
                && (held - due).Duration() < TimeSpan.FromHours(1)
                && string.Equals(item.Ref, reference, StringComparison.OrdinalIgnoreCase));
    }

    /// <summary>
    /// A candidate the person has not switched off: its kind is on, it is not about a topic they muted, and a pass at a
    /// level that cannot prepare anything does not say it prepared something.
    /// </summary>
    private static bool Wanted(BotInitiative settings, OutreachCandidate candidate) =>
        candidate.Kind switch
        {
            OutreachKind.HeadsUp or OutreachKind.Prep => settings.Kinds.HeadsUp,
            OutreachKind.DraftReady => settings.Kinds.ReadyDraft && settings.Level is not InitiativeLevel.Suggest,
            _ => true,
        }
        && !IsMuted(settings, candidate.Text, candidate.Ref);

    private async Task<bool> StartedForBrief(Run run, CancellationToken cancellationToken) =>
        run.TriggerMessageId is { } triggerId
        && await messages.FindMessage(triggerId, cancellationToken) is { } start
        && start.Parts.OfType<TextPart>().Any(part => InitiativePass.IsBriefStart(part.Text));

    #endregion

    #region The Morning Brief

    /// <summary>
    /// The brief for a pass that was started for it: what the pass found, with what needs the person and what was
    /// prepared counted by the server. A brief with nothing in it is not sent, and the person's card says so.
    /// </summary>
    private async Task Brief(
        Run run,
        bool tainted,
        PassBrief? found,
        BotInitiative settings,
        Bot bot,
        List<OutreachItem> open,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        if (!settings.Kinds.MorningBrief)
        {
            return;
        }

        var since = settings.LastBriefAt ?? now - TimeSpan.FromDays(1);
        var zone = ZoneOf(settings.QuietHours.TimeZone);
        var plan = await initiatives.FindPlan(bot.Id, settings.AudienceUserId, cancellationToken);
        var due = (plan?.Content.Loops ?? [])
            .Where(entry => entry.Due is { } at && at <= EndOfDay(zone, now) && !IsMuted(settings, entry.Text, entry.SourceRef))
            .Take(MostBriefLines)
            .ToList();
        var approvals = await toolCalls.ListWaitingFor(bot.Id, settings.AudienceUserId, cancellationToken);
        var drafts = await outreach.ListSentSince(bot.Id, settings.AudienceUserId, OutreachKind.DraftReady, since, cancellationToken);
        var notes = await memory.CountUpdatedSince(bot.Id, settings.AudienceUserId, since, cancellationToken);

        List<string> needsYou =
        [
            .. approvals.Take(MostBriefLines).Select(call =>
                $"Approve {Titled(call.Title, call.ToolName)}, waiting {OutreachBrief.Waited(now - (call.Since ?? now))}"),
            .. due.Select(entry => $"Due: {entry.Text}"),
        ];
        List<string> prepared = [.. drafts.Take(MostBriefLines).Select(draft => draft.Text)];

        if (notes > 0)
        {
            prepared.Add($"Updated {notes} {(notes == 1 ? "note" : "notes")} about you");
        }

        var text = OutreachBrief.Compose(found?.Calendar ?? [], needsYou, prepared, found?.Suggestions ?? []);

        settings.LastBriefAt = now;
        settings.LastBriefSent = text is not null;

        if (text is not null)
        {
            await Queue(
                settings,
                bot,
                open,
                new(OutreachKind.MorningBrief, text, null, null, tainted || due.Any(entry => entry.Tainted), run.Id, null),
                now,
                cancellationToken);
        }
    }

    private static DateTimeOffset EndOfDay(TimeZoneInfo zone, DateTimeOffset now) =>
        InitiativeSchedule.NextMidnight(zone, now);

    #endregion

    #region A Draft Waiting For An Approval

    /// <summary>
    /// The pass holds an approval: a call it asked about that waits for the person. Its conversation is shown for as long
    /// as it holds one, with the approval card in it, and the person's main conversation gets a line that says so and
    /// links to it. The arguments are never in the line, only the tool's title.
    /// </summary>
    private async Task HoldDrafts(
        Run run,
        ChatThread pass,
        bool tainted,
        BotInitiative settings,
        Bot bot,
        List<OutreachItem> open,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        var waiting = (await toolCalls.ListWaitingCalls(pass.Id, cancellationToken))
            .Where(call => !ComputerTools.HoldsScreen(call.ToolName))
            .Take(MostDrafts)
            .ToList();

        if (waiting.Count == 0 || !settings.Kinds.ReadyDraft)
        {
            return;
        }

        pass.ArchivedAt = null;
        pass.Title = $"Prepared by {bot.Name}";
        pass.LastActivityAt = now;

        foreach (var call in waiting)
        {
            await Queue(
                settings,
                bot,
                open,
                new(
                    OutreachKind.DraftReady,
                    $"I prepared {Titled(call.Title, call.ToolName)}.",
                    $"{ToolCallRef}{call.ToolCallId}",
                    null,
                    tainted,
                    run.Id,
                    pass.Id),
                now,
                cancellationToken);
        }
    }

    private static Guid? DraftCallId(OutreachItem item) =>
        item is { Kind: OutreachKind.DraftReady, DraftThreadId: not null, Ref: { } reference }
        && reference.StartsWith(ToolCallRef, StringComparison.Ordinal)
        && Guid.TryParse(reference.AsSpan(ToolCallRef.Length), out var id)
            ? id
            : null;

    private static OutreachApprovalResponse DraftApproval(OutreachItem item, Guid id, ToolCall? call)
    {
        if (call is null || call.ThreadId != item.DraftThreadId || call.RunId != item.RunId
            || call.AudienceUserId != item.AudienceUserId || ComputerTools.HoldsScreen(call.ToolName))
        {
            return new(id, "closed", null);
        }

        var state = call.Status switch
        {
            ToolCallStatus.PendingApproval => "pending",
            ToolCallStatus.Denied when call.DecidedByUserId is not null => "denied",
            _ when call.DecidedByUserId is not null => "approved",
            _ => "closed",
        };
        var arguments = call.Arguments.ValueKind is JsonValueKind.Undefined ? null : call.Arguments.GetRawText();
        return new(id, state, arguments);
    }

    private static string Titled(string? title, string toolName) =>
        NoteText.Flatten(string.IsNullOrWhiteSpace(title) ? toolName : title);

    #endregion

    #region Holding And Posting

    /// <summary>One thing to say, before it is checked against what was said and given its time.</summary>
    private sealed record Saying(
        OutreachKind Kind,
        string Text,
        string? Ref,
        DateTimeOffset? When,
        bool Tainted,
        Guid RunId,
        Guid? DraftThreadId);

    /// <summary>
    /// Holds one thing to say, unless the same thing was said in the last seven days, is already held, or was put
    /// down and has not changed. It goes out at its time, or now, and quiet hours move what they hold to their end.
    /// </summary>
    private async Task Queue(
        BotInitiative settings,
        Bot bot,
        List<OutreachItem> open,
        Saying saying,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        var fingerprint = Fingerprint(saying.Text, saying.Ref);

        if (open.Any(item => item.Fingerprint == fingerprint)
            || await outreach.HasSaid(bot.Id, settings.AudienceUserId, fingerprint, now - sayAgainAfter, cancellationToken))
        {
            return;
        }

        var ready = saying.When is { } at && at > now ? at : now;
        var quietEnd = InitiativeSchedule.QuietEnd(settings.QuietHours, ZoneOf(settings.QuietHours.TimeZone), ready);
        var heldInQuiet = saying.Kind is OutreachKind.HeadsUp or OutreachKind.Prep;
        var item = new OutreachItem
        {
            SpaceId = bot.SpaceId,
            BotId = bot.Id,
            AudienceUserId = settings.AudienceUserId,
            Kind = saying.Kind,
            Text = saying.Text,
            Ref = saying.Ref,
            Fingerprint = fingerprint,
            SendAt = heldInQuiet ? quietEnd ?? ready : ready,
            PushAt = quietEnd ?? ready,
            DraftThreadId = saying.DraftThreadId,
            RunId = saying.RunId,
            Tainted = saying.Tainted,
            CreatedAt = now,
        };
        outreach.Add(item);
        open.Add(item);
    }

    /// <summary>
    /// Posts what is due and says which pushes are due, then writes the next moment anything waits. A person who has
    /// turned initiative off, paused, left the space, or whose bot may no longer take initiative is sent nothing.
    /// </summary>
    private async Task<OutreachDelivery?> Settle(
        BotInitiative settings,
        Bot bot,
        List<OutreachItem> open,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        ChatThread? main = null;
        var push = false;

        if (await MayReachOut(settings, bot, now, cancellationToken))
        {
            foreach (var item in open.Where(item => item.State is OutreachState.Held && item.SendAt <= now).ToList())
            {
                main ??= await FindMainThread(bot, settings.AudienceUserId, now, cancellationToken);
                await Post(item, bot, main, now, cancellationToken);
            }

            foreach (var item in open.Where(item => item.State is OutreachState.Sent && item.PushAt <= now))
            {
                // The push names the conversation it is about, which holds a message sent earlier when quiet hours held it back.
                main ??= await FindMainThread(bot, settings.AudienceUserId, now, cancellationToken);
                item.PushAt = null;
                push = true;
            }
        }

        settings.NextOutreachAt = open
            .Select(item => item.State is OutreachState.Held ? item.SendAt : item.PushAt)
            .Where(moment => moment is not null)
            .Min();
        return main is null && !push ? null : new(bot.SpaceId, settings.AudienceUserId, bot.Id, main?.Id, push);
    }

    private async Task Post(OutreachItem item, Bot bot, ChatThread main, DateTimeOffset now, CancellationToken cancellationToken)
    {
        var message = new Message
        {
            Role = MessageRole.Assistant,
            AuthorBotId = bot.Id,
            Mark = MessageMark.Initiative,
            Tainted = item.Tainted,
            Parts = [new TextPart(item.Text)],
            CreatedAt = now,
        };
        await messages.AppendMessages(main, [message], cancellationToken);
        main.LastActivityAt = now;
        item.State = OutreachState.Sent;
        item.MessageId = message.Id;
        item.SentAt = now;
        item.SendAt = null;
        logger.LogInformation("Bot {BotId} reached out first with a {Kind} message in thread {ThreadId}", bot.Id, item.Kind, main.Id);
    }

    private async Task<ChatThread> FindMainThread(Bot bot, Guid userId, DateTimeOffset now, CancellationToken cancellationToken)
    {
        await threads.AddMainThread(bot.Id, userId, now, cancellationToken);
        var main = await threads.FindMainThread(bot.Id, userId, cancellationToken)
            ?? throw new InvalidOperationException($"The main conversation of bot {bot.Id} could not be made.");
        return await threads.GetThreadForUpdate(main.Id, cancellationToken)
            ?? throw new InvalidOperationException($"The main conversation of bot {bot.Id} is no longer visible.");
    }

    private async Task<bool> MayReachOut(BotInitiative settings, Bot bot, DateTimeOffset now, CancellationToken cancellationToken) =>
        policies.Deployment.AllowInitiative
        && settings.Level is not InitiativeLevel.Off
        && !(settings.PausedUntil > now)
        && bot is { Status: BotStatus.Active, InitiativeAllowed: true }
        && await accounts.FindRole(settings.SpaceId, settings.AudienceUserId, cancellationToken) is not null;

    #endregion

    #region Small Things

    /// <summary>A hash of what a message says and what it is about, so the same thing said twice is noticed.</summary>
    private static string Fingerprint(string text, string? reference) =>
        Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes($"{text.Trim().ToLowerInvariant()}|{reference?.Trim().ToLowerInvariant()}")));

    /// <summary>What "stop reminding me" mutes: what the item is about when it says, and its words when it does not.</summary>
    private static string Topic(OutreachItem item)
    {
        var topic = NoteText.Flatten(item.Ref ?? item.Text);
        return topic.Length > TopicLength ? topic[..TopicLength] : topic;
    }

    private static string KindWords(OutreachKind kind) => kind switch
    {
        OutreachKind.HeadsUp => "heads-ups",
        OutreachKind.Prep => "preparation notes",
        OutreachKind.DraftReady => "drafts",
        OutreachKind.OpenLoop => "open loop reminders",
        OutreachKind.Idea => "ideas",
        _ => "morning briefs",
    };

    private static TimeZoneInfo ZoneOf(string name) =>
        TimeZoneInfo.TryFindSystemTimeZoneById(name, out var zone) ? zone : TimeZoneInfo.Utc;

    #endregion
}
