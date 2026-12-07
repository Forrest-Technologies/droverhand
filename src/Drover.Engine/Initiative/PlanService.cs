namespace Drover.Engine.Initiative;

public sealed record PlanWriter(
    Guid BotId,
    Guid UserId,
    Guid? ThreadId,
    Guid RunId,
    Guid ToolCallId,
    bool Tainted = false,
    string? TaintSource = null);


public sealed record PlanWrite(
    string Operation,
    PlanList List,
    Guid? EntryId,
    string? Text,
    DateTimeOffset? Due,
    bool ClearsDue = false);


public sealed record PlanResult(PlanEntry Entry, PlanEntry? Before, string Operation, int Used, NoteLimits Limits);


/// <summary>
/// The game plan one bot keeps for one person. A bot writes only its own plan for a private run's person, and a
/// person writes only their own plan through the API. Taint remains a record and is never exposed to a model.
/// </summary>
public sealed class PlanService(
    InitiativeRepository initiatives,
    BotRepository bots,
    ThreadRepository threads,
    MessageRepository messages,
    InitiativeService initiative,
    MemoryService memory,
    PolicyService policies,
    TimeProvider time)
{
    #region Public Methods

    public async Task<(PlanContent Plan, NoteLimits Limits)> List(
        PlanWriter writer,
        CancellationToken cancellationToken)
    {
        var opened = await Open(writer, cancellationToken);
        var plan = await FindPlan(writer, cancellationToken);
        return (plan?.Content ?? PlanContent.Empty, opened.Limits);
    }

    public async Task<PlanResult> Update(
        PlanWriter writer,
        PlanWrite change,
        CancellationToken cancellationToken)
    {
        var opened = await Open(writer, cancellationToken);
        await initiatives.Lock(writer.BotId, writer.UserId, cancellationToken);
        var plan = await GetOrCreate(opened.Bot, writer.UserId, cancellationToken);
        var before = change.EntryId is { } id ? Find(plan.Content, id) : null;

        if (change.Operation is "change" or "remove" && before is null)
        {
            throw new BuiltinToolException(
                $"There is no plan entry with the id {change.EntryId}. plan_read shows the plan.");
        }

        if (change.Operation is "remove")
        {
            plan.Content = Remove(plan.Content, before!.Value.Entry);
            plan.UpdatedAt = time.GetUtcNow();
            return new(before.Value.Entry, before.Value.Entry, "remove", Used(plan.Content), opened.Limits);
        }

        var text = NoteText.Flatten(change.Text ?? string.Empty);
        if (text.Length == 0)
        {
            throw new BuiltinToolException("The argument text is required for a plan entry.");
        }

        if (text.Length > opened.Limits.NoteCharacters)
        {
            throw new BuiltinToolException(
                $"""
                This plan entry is {text.Length} characters long, and one entry may hold at most
                {opened.Limits.NoteCharacters}. Keep one idea to an entry and try again.
                """.ReplaceLineEndings(" "));
        }

        var oldUsed = before is { } held
            ? Used(plan.Content) - held.Entry.Text.Length
            : Used(plan.Content);
        if (oldUsed + text.Length > opened.Limits.NotesCharacters)
        {
            throw new BuiltinToolException(
                $"""
                The game plan holds {oldUsed} of the {opened.Limits.NotesCharacters} characters it may hold, and this
                entry needs {text.Length}. Nothing changed. Remove or shorten an entry, then try again.
                """.ReplaceLineEndings(" "));
        }

        var now = time.GetUtcNow();
        var source = await SourceRef(writer, cancellationToken);
        var due = change.ClearsDue
            ? null
            : change.Due ?? before?.Entry.Due;
        var entry = new PlanEntry(
            before?.Entry.Id ?? Guid.CreateVersion7(),
            text,
            due,
            writer.Tainted && writer.TaintSource is { Length: > 0 } sourceName
                ? $"tool:{sourceName}"
                : "conversation",
            source,
            writer.Tainted || before?.Entry.Tainted == true,
            now);
        var content = before is { } current ? Remove(plan.Content, current.Entry) : plan.Content;
        plan.Content = content.Change(change.List, entries => [.. entries, entry]);
        plan.UpdatedAt = now;
        return new(entry, before?.Entry, change.Operation, oldUsed + text.Length, opened.Limits);
    }

    public async Task<PlanContent?> ListForPerson(
        Guid botId,
        Guid userId,
        CancellationToken cancellationToken) =>
        await bots.FindBot(botId, cancellationToken) is null
            ? null
            : (await FindPlan(botId, userId, cancellationToken))?.Content ?? PlanContent.Empty;

    public async Task<PlanEntry?> AddByPerson(
        Guid botId,
        Guid userId,
        PlanList list,
        string text,
        DateTimeOffset? due,
        CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return null;
        }

        var limits = memory.LimitsFor(bot.MemorySettings);
        var flattened = NoteText.Flatten(text);
        RefusePersonEntry(flattened, limits);
        await initiatives.Lock(botId, userId, cancellationToken);
        var plan = await GetOrCreate(bot, userId, cancellationToken);
        RefusePersonTotal(Used(plan.Content), flattened.Length, limits);
        var now = time.GetUtcNow();
        var entry = new PlanEntry(Guid.CreateVersion7(), flattened, due, "person", null, false, now);
        plan.Content = plan.Content.Change(list, entries => [.. entries, entry]);
        plan.UpdatedAt = now;
        return entry;
    }

    public async Task<PlanEntry?> ChangeByPerson(
        Guid botId,
        Guid userId,
        Guid entryId,
        PlanList list,
        string text,
        DateTimeOffset? due,
        bool clearsDue,
        CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return null;
        }

        var limits = memory.LimitsFor(bot.MemorySettings);
        var flattened = NoteText.Flatten(text);
        RefusePersonEntry(flattened, limits);
        await initiatives.Lock(botId, userId, cancellationToken);
        var plan = await initiatives.FindPlan(botId, userId, cancellationToken);
        if (plan is null || Find(plan.Content, entryId) is not { } before)
        {
            return null;
        }

        RefusePersonTotal(Used(plan.Content) - before.Entry.Text.Length, flattened.Length, limits);
        var old = before.Entry;
        var entry = old with
        {
            Text = flattened,
            Due = clearsDue ? null : due ?? old.Due,
            Source = old.Tainted ? old.Source : "person",
            SourceRef = old.Tainted ? old.SourceRef : null,
            UpdatedAt = time.GetUtcNow(),
        };
        var content = Remove(plan.Content, old);
        plan.Content = content.Change(list, entries => [.. entries, entry]);
        plan.UpdatedAt = entry.UpdatedAt;
        return entry;
    }

    public async Task<PlanEntry?> RemoveByPerson(
        Guid botId,
        Guid userId,
        Guid entryId,
        CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is null)
        {
            return null;
        }

        await initiatives.Lock(botId, userId, cancellationToken);
        var plan = await initiatives.FindPlan(botId, userId, cancellationToken);
        if (plan is null || Find(plan.Content, entryId) is not { } before)
        {
            return null;
        }

        plan.Content = Remove(plan.Content, before.Entry);
        plan.UpdatedAt = time.GetUtcNow();
        return before.Entry;
    }

    #endregion

    #region Private Methods

    private async Task<(Bot Bot, NoteLimits Limits)> Open(PlanWriter writer, CancellationToken cancellationToken)
    {
        if (!policies.Deployment.AllowInitiative
            || await bots.FindBot(writer.BotId, cancellationToken) is not { } bot
            || !bot.InitiativeAllowed)
        {
            throw new BuiltinToolException(
                "Initiative is off on this server or for this bot, so no game plan is kept.");
        }

        if (!await initiative.IsEnabledFor(bot, writer.UserId, cancellationToken))
        {
            throw new BuiltinToolException("Initiative is off for this person, so no game plan is kept.");
        }

        if (writer.ThreadId is not { } threadId
            || await threads.FindThread(threadId, cancellationToken) is not { } thread
            || thread.AudienceUserId != writer.UserId)
        {
            throw new BuiltinToolException(
                "A game plan is kept only in a private conversation with the person it belongs to.");
        }

        return (bot, memory.LimitsFor(bot.MemorySettings));
    }

    private Task<BotPlan?> FindPlan(PlanWriter writer, CancellationToken cancellationToken) =>
        FindPlan(writer.BotId, writer.UserId, cancellationToken);

    private Task<BotPlan?> FindPlan(Guid botId, Guid userId, CancellationToken cancellationToken) =>
        initiatives.FindPlan(botId, userId, cancellationToken);

    private async Task<BotPlan> GetOrCreate(Bot bot, Guid userId, CancellationToken cancellationToken)
    {
        if (await initiatives.FindPlan(bot.Id, userId, cancellationToken) is { } existing)
        {
            return existing;
        }

        var plan = new BotPlan
        {
            SpaceId = bot.SpaceId,
            BotId = bot.Id,
            AudienceUserId = userId,
            UpdatedAt = time.GetUtcNow(),
        };
        initiatives.Add(plan);
        return plan;
    }

    private async Task<string?> SourceRef(PlanWriter writer, CancellationToken cancellationToken) =>
        writer.ThreadId is { } threadId
            ? (await messages.FindReplyWithCall(
                threadId,
                writer.RunId,
                writer.ToolCallId,
                cancellationToken))?.Id.ToString()
            : null;

    private static (PlanList List, PlanEntry Entry)? Find(PlanContent plan, Guid id)
    {
        foreach (var list in Enum.GetValues<PlanList>())
        {
            var entries = list switch
            {
                PlanList.Goals => plan.Goals,
                PlanList.Upcoming => plan.Upcoming,
                PlanList.Loops => plan.Loops,
                _ => plan.Ideas,
            };
            if (entries.FirstOrDefault(entry => entry.Id == id) is { } entry)
            {
                return (list, entry);
            }
        }

        return null;
    }

    private static PlanContent Remove(PlanContent plan, PlanEntry entry) =>
        plan with
        {
            Goals = [.. plan.Goals.Where(found => found.Id != entry.Id)],
            Upcoming = [.. plan.Upcoming.Where(found => found.Id != entry.Id)],
            Loops = [.. plan.Loops.Where(found => found.Id != entry.Id)],
            Ideas = [.. plan.Ideas.Where(found => found.Id != entry.Id)],
        };

    private static int Used(PlanContent plan) => plan.Entries.Sum(entry => entry.Text.Length);

    private static void RefusePersonEntry(string text, NoteLimits limits)
    {
        if (text.Length == 0)
        {
            throw new InitiativeException("Write the plan entry first.");
        }

        if (text.Length > limits.NoteCharacters)
        {
            throw new InitiativeException(
                $"""
                A plan entry may hold at most {limits.NoteCharacters} characters, and this one has {text.Length}.
                Keep one idea to an entry.
                """.ReplaceLineEndings(" "));
        }
    }

    private static void RefusePersonTotal(int used, int adding, NoteLimits limits)
    {
        if (used + adding > limits.NotesCharacters)
        {
            throw new InitiativeException(
                $"""
                The game plan holds {used} of the {limits.NotesCharacters} characters it may hold, and this entry
                needs {adding}. Shorten or remove an entry first.
                """.ReplaceLineEndings(" "));
        }
    }

    #endregion
}
