namespace Drover.Server.Threads;

/// <summary>
/// Threads and messages. Reads run under the tenant scope filter, where row-level security hides another person's
/// private thread, so it is simply not found. Posting a message starts a run, or hands the message to the one under
/// way, and tells the workers after the commit, so that endpoint sits outside the filter and the service opens its
/// own scope.
/// </summary>
public static class ThreadEndpoints
{
    #region Constants

    private const long SearchBodyLimit = 4 * 1024;

    private const int DefaultMessagePage = 50;

    #endregion

    #region Public Methods

    public static IEndpointRouteBuilder MapThreadEndpoints(this RouteGroupBuilder space)
    {
        var threads = space.MapGroup("/threads").AddEndpointFilter<TenantScopeFilter>();
        threads.MapGet("", ListOwnedThreads)
            .WithName("ListOwnedThreads")
            .WithSummary("The caller's own unarchived conversations across bots in this space, newest activity first.");
        threads.MapGet("/{threadId:guid}", GetThread).WithName("GetThread");
        threads.MapGet("/{threadId:guid}/messages", ListMessages).WithName("ListMessages");
        threads.MapPut("/{threadId:guid}/messages/{messageId:guid}/outreach/feedback", GiveOutreachFeedback)
            .WithName("GiveOutreachFeedback")
            .WithSummary("Records whether a message a bot wrote on its own was useful or wanted less of, for the person it was written to. A null answer takes it back. The counts per kind are given to the bot's next planning pass.");
        threads.MapPost("/{threadId:guid}/messages/{messageId:guid}/outreach/dismiss", DismissOutreach)
            .WithName("DismissOutreach")
            .WithSummary("Puts a message a bot wrote on its own down for the person it was written to: it is not raised again until its words change. With stopReminding its topic joins their muted topics for the bot.");
        threads.MapGet("/{threadId:guid}/messages/page", ListMessagePage)
            .WithName("ListMessagePage")
            .WithSummary("One page of the conversation, oldest first. Cursors are message ids. The newest page, or the one before the message in before: at least limit messages, widened back to the person's message that opens its first turn, never more than 200 messages back. With from, the conversation from that message on; with around, from the turn that message stands in on. A page that reaches the end ends with the pending messages. 404 when a cursor names no message of the conversation shown.");
        threads.MapGet("/{threadId:guid}/summary", GetConversationSummary)
            .WithName("GetConversationSummary")
            .WithSummary("The server's running summary of a main thread. Text is null until one is written, and always for a side chat.");
        threads.MapGet("/{threadId:guid}/tool-events", ListToolEvents)
            .WithName("ListToolEvents")
            .WithSummary("The tool events of the thread's runs, as their logs hold them, already redacted, so a client can show past tool calls as it showed them live. With runs, a comma-separated list of root run ids, only those runs and the work they handed down.");
        threads.MapGet("/{threadId:guid}/models", GetModels)
            .WithName("GetConversationModels")
            .WithSummary("The models the conversation may answer with: the bot's own, the one chosen in its place, and every model it may choose.");
        threads.MapPut("/{threadId:guid}/model", ChooseModel)
            .WithName("ChooseConversationModel")
            .WithSummary("Makes the conversation answer with another of the bot's models from its next run, at the reasoning effort and web search it names. The request is the whole wanted state. Null model, effort and web search go back to the bot's own. A model the bot may not use, one that could cost more than the space allows, or an effort or web search the model does not have, is refused.");
        threads.MapPut("/{threadId:guid}/project", SetProject)
            .WithName("SetThreadProject")
            .WithSummary("Moves a conversation into a project of the same space, or out of its project when projectId is null. Only the conversation's owner may move it.");

        space.MapPost("/threads/search", SearchMessages)
            .WithBodyLimit(SearchBodyLimit)
            .WithName("SearchMessages")
            .WithSummary("The messages of the caller's conversations whose words match the query in the request body, best match first, each with a snippet around the match. The caller's own and the shared conversations of the space are searched, or only their own with mineOnly.");
        space.MapGet("/threads/{threadId:guid}/export", ExportConversation)
            .WithName("ExportConversation")
            .WithSummary("The conversation as a file to keep: format=markdown (the default) or format=json, the versioned ConversationExport. Tool calls are listed by name and outcome, files by name and size.");

        space.MapDelete("/threads/{threadId:guid}", DeleteSideChat)
            .WithName("DeleteSideChat")
            .WithSummary("Permanently deletes a private side chat owned by the caller when no run is active.");

        space.MapPost("/threads/{threadId:guid}/context/clear", ClearContext)
            .WithName("ClearConversationContext")
            .WithSummary("Clears the conversation's context: from now on no model is given anything said up to this point. The messages stay in the conversation. Only the conversation's owner may, while no run works on the thread.");
        space.MapPost("/threads/{threadId:guid}/context/restore", RestoreContext)
            .WithName("RestoreConversationContext")
            .WithSummary("Gives the model the whole conversation again after its context was cleared. Only the conversation's owner may, while no run works on the thread.");

        space.MapPost("/threads/{threadId:guid}/messages", PostMessage)
            .WithName("PostMessage")
            .WithSummary("Stores the message and returns the run that answers it. While a run is active the message is pending: it steers that run or waits for it to end, as whenBusy says.");
        space.MapPost("/threads/{threadId:guid}/messages/{messageId:guid}/steer", SteerMessage)
            .WithName("SteerMessage")
            .WithSummary("Changes one of the caller's queued messages to steer the named active run at its next step.");
        space.MapPost("/threads/{threadId:guid}/messages/{messageId:guid}/regenerate", Regenerate)
            .WithName("RegenerateReply")
            .WithSummary("Answers again the person's message a bot's reply answers. The reply and everything after it are kept as the earlier version; the new run answers with the conversation's current model. Only the message's author may, while no run works on the thread.");
        space.MapPost("/threads/{threadId:guid}/messages/{messageId:guid}/edit", EditMessage)
            .WithName("EditMessage")
            .WithSummary("Stores a new version of the caller's message in its place and answers it with a new run. The message and everything after it are kept as the earlier version.");
        space.MapPost("/threads/{threadId:guid}/messages/{messageId:guid}/show", ShowVersion)
            .WithName("ShowMessageVersion")
            .WithSummary("Shows this version of its place in the conversation, with what followed it, in place of the version shown. The next run reads the version shown.");
        space.MapPost("/threads/{threadId:guid}/messages/{messageId:guid}/fork", ForkConversation)
            .WithName("ForkConversation")
            .WithSummary("Starts a new side chat with the same bot, private to the caller, that holds what was said up to and including this message: each person's words and files and each reply's words, sources and files. Tool calls, their results and reasoning stay in the conversation they were made in, which is not changed. Anyone who can read the conversation may fork it.");
        space.MapDelete("/threads/{threadId:guid}/messages/{messageId:guid}", DeleteMessage)
            .WithName("DeleteMessage")
            .WithSummary("Deletes the caller's message, or a reply written for them with the messages of its run. It leaves the conversation, the model's history, search, and exports, and can be put back for ten minutes. Only while no run works on the thread, except an unsent message, which is unsent and cannot be put back.");
        space.MapPost("/threads/{threadId:guid}/messages/{messageId:guid}/restore", RestoreMessage)
            .WithName("RestoreMessage")
            .WithSummary("Puts back a message the caller deleted, within ten minutes and only while the conversation is as the deletion left it.");
        space.MapPut("/threads/{threadId:guid}/messages/{messageId:guid}", ChangeMessage)
            .WithName("ChangeMessage")
            .WithSummary("Rewrites the words of a reply written for the caller, in place: no new version, no new run. An unsent message of theirs may be rewritten too; a sent one is edited and sent again.");
        space.MapGet("/threads/{threadId:guid}/messages/{messageId:guid}/reactions", ListReactions)
            .WithName("ListReactions")
            .WithSummary("How each reaction key stands on one message: its count, and whether the caller is one of them.");
        space.MapPut("/threads/{threadId:guid}/messages/{messageId:guid}/reactions/{key}", AddReaction)
            .WithName("AddReaction")
            .WithSummary("Adds the caller's reaction to a shown message, or leaves it as it is when already there, and returns the message's reactions. Good and bad exclude each other.");
        space.MapDelete("/threads/{threadId:guid}/messages/{messageId:guid}/reactions/{key}", RemoveReaction)
            .WithName("RemoveReaction")
            .WithSummary("Removes the caller's own reaction from a shown message, or leaves it as it is when already gone, and returns the message's reactions.");
        space.MapPut("/threads/{threadId:guid}/seen", MarkThreadSeen)
            .WithName("MarkThreadSeen")
            .WithSummary("Marks the thread seen by the caller as far as its newest message, on every screen of theirs.");
        return space;
    }

    #endregion

    #region Endpoints

    private static async Task<Ok<List<ThreadSummary>>> ListOwnedThreads(HttpContext context, ThreadService threads)
    {
        var found = await threads.ListOwnedThreads(context.GetSpaceAccess().UserId, context.RequestAborted);
        return TypedResults.Ok(found.Select(view => view.Thread.ToSummary(view.ActiveRunId, view.Attention)).ToList());
    }

    private static async Task<Results<Ok<MessageSearchResult>, ProblemHttpResult>> SearchMessages(
        SearchMessagesRequest request,
        HttpContext context,
        TenantScope scope,
        ConversationSearchLimiter limiter,
        ConversationSearchService search)
    {
        if (ConversationSearchService.Refusal(request.Query) is { } refusal)
        {
            return TypedResults.Problem(title: refusal, statusCode: StatusCodes.Status400BadRequest);
        }

        var access = context.GetSpaceAccess();
        using var lease = limiter.TryAcquire(access.SpaceId, access.UserId);

        if (lease is null)
        {
            return TypedResults.Problem(
                title: "Too many conversation searches are running right now. Try again in a moment.",
                statusCode: StatusCodes.Status429TooManyRequests);
        }

        await using var work = await scope.Begin(context.RequestAborted);
        return TypedResults.Ok(await search.Search(request.Query!, request.Before, request.MineOnly, context.RequestAborted));
    }

    private static async Task<Results<Ok<ThreadSummary>, NotFound>> GetThread(Guid threadId, HttpContext context, ThreadService threads) =>
        await threads.FindThread(threadId, context.GetSpaceAccess().UserId, context.RequestAborted) is { } view
            ? TypedResults.Ok(view.Thread.ToSummary(view.ActiveRunId, view.Attention) with
            {
                LastRunTiming = view.LastRunTiming,
            })
            : TypedResults.NotFound();

    private static async Task<Results<NoContent, NotFound, ForbidHttpResult, ProblemHttpResult>> DeleteSideChat(
        Guid threadId,
        HttpContext context,
        ThreadService threads)
    {
        var outcome = await threads.DeleteSideChat(threadId, context.GetSpaceAccess().UserId, context.RequestAborted);
        return outcome switch
        {
            ThreadDeletionOutcome.Deleted => TypedResults.NoContent(),
            ThreadDeletionOutcome.NotFound => TypedResults.NotFound(),
            ThreadDeletionOutcome.Forbidden => TypedResults.Forbid(),
            ThreadDeletionOutcome.Protected => TypedResults.Problem(
                title: "Only side chats can be deleted.",
                statusCode: StatusCodes.Status409Conflict),
            _ => TypedResults.Problem(
                title: "Wait for the bot to finish, or stop it, then try again.",
                statusCode: StatusCodes.Status409Conflict),
        };
    }

    private static async Task<Results<Ok<ThreadSummary>, NotFound, ForbidHttpResult>> SetProject(
        Guid threadId,
        SetThreadProjectRequest request,
        HttpContext context,
        ThreadService threads)
    {
        var outcome = await threads.SetProject(threadId, request.ProjectId, context.GetSpaceAccess().UserId, context.RequestAborted);
        return outcome switch
        {
            { Outcome: ProjectMembershipOutcome.Updated, Thread: { } view } =>
                TypedResults.Ok(view.Thread.ToSummary(view.ActiveRunId, view.Attention)),
            { Outcome: ProjectMembershipOutcome.Forbidden } => TypedResults.Forbid(),
            _ => TypedResults.NotFound(),
        };
    }

    private static async Task<Results<NoContent, NotFound>> MarkThreadSeen(Guid threadId, HttpContext context, ThreadService threads) =>
        await threads.MarkSeen(threadId, context.GetSpaceAccess().UserId, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.NotFound();

    private static async Task<Results<Ok<ConversationSummary>, NotFound>> GetConversationSummary(
        Guid threadId,
        HttpContext context,
        ThreadService threads) =>
        await threads.GetSummary(threadId, context.RequestAborted) is { } summary
            ? TypedResults.Ok(summary)
            : TypedResults.NotFound();

    private static async Task<Results<Ok<ConversationModelChoice>, NotFound>> GetModels(
        Guid threadId,
        bool? allConnections,
        HttpContext context,
        ThreadService threads) =>
        await threads.GetModels(threadId, allConnections is true, context.RequestAborted) is { } choice
            ? TypedResults.Ok(choice)
            : TypedResults.NotFound();

    private static async Task<Results<Ok<ConversationModelChoice>, NotFound, ProblemHttpResult>> ChooseModel(
        Guid threadId,
        ChooseModelRequest request,
        bool? allConnections,
        HttpContext context,
        ThreadService threads)
    {
        var outcome = await threads.ChooseModel(
            threadId,
            request.Model,
            request.ConnectionId,
            request.ReasoningEffort,
            request.WebSearch,
            allConnections is true,
            context.RequestAborted);
        return outcome switch
        {
            { Choice: { } choice } => TypedResults.Ok(choice),
            { Problem: { } problem } => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.NotFound(),
        };
    }

    private static async Task<Results<Ok<OutreachResponse>, NotFound, ProblemHttpResult>> GiveOutreachFeedback(
        Guid threadId,
        Guid messageId,
        OutreachFeedbackRequest request,
        HttpContext context,
        OutreachService outreach)
    {
        OutreachFeedback? feedback = null;

        if (request.Feedback is not null && (feedback = Words.Read<OutreachFeedback>(request.Feedback)) is null)
        {
            return TypedResults.Problem(title: "The answer is useful or less_of_this.", statusCode: StatusCodes.Status400BadRequest);
        }

        return await outreach.GiveFeedback(threadId, messageId, feedback, context.RequestAborted) is { } item
            ? TypedResults.Ok(item.ToResponse())
            : TypedResults.NotFound();
    }

    private static async Task<Results<Ok<OutreachResponse>, NotFound>> DismissOutreach(
        Guid threadId,
        Guid messageId,
        OutreachDismissRequest request,
        HttpContext context,
        OutreachService outreach) =>
        await outreach.Dismiss(threadId, messageId, request.StopReminding, context.RequestAborted) is { } item
            ? TypedResults.Ok(item.ToResponse())
            : TypedResults.NotFound();

    private static async Task<Results<Ok<List<MessageResponse>>, NotFound>> ListMessages(
        Guid threadId,
        HttpContext context,
        ThreadService threads,
        OutreachService outreach)
    {
        if (await threads.ListMessages(threadId, context.RequestAborted) is not { } messages)
        {
            return TypedResults.NotFound();
        }

        var versions = await threads.ListVersions(threadId, context.RequestAborted);
        return TypedResults.Ok(await Responses(messages, versions, context, threads, outreach));
    }

    private static async Task<Results<Ok<MessagePageResponse>, NotFound, ProblemHttpResult>> ListMessagePage(
        Guid threadId,
        Guid? before,
        Guid? from,
        Guid? around,
        int? limit,
        HttpContext context,
        ThreadService threads,
        OutreachService outreach)
    {
        Guid?[] cursors = [before, from, around];
        if (cursors.Count(cursor => cursor is not null) > 1)
        {
            return TypedResults.Problem(title: "Ask for a page by one of before, from, and around.", statusCode: StatusCodes.Status400BadRequest);
        }

        if (limit is < 1)
        {
            return TypedResults.Problem(title: "limit is at least 1.", statusCode: StatusCodes.Status400BadRequest);
        }

        var page = await threads.ListMessagePage(threadId, before, from, around, limit ?? DefaultMessagePage, context.RequestAborted);
        if (page is null)
        {
            return TypedResults.NotFound();
        }

        var versions = await threads.ListVersions(threadId, page.Messages, context.RequestAborted);
        return TypedResults.Ok(new MessagePageResponse(await Responses(page.Messages, versions, context, threads, outreach), page.HasEarlier));
    }

    private static async Task<Results<Ok<List<RunEventResponse>>, NotFound, ProblemHttpResult>> ListToolEvents(
        Guid threadId,
        string? runs,
        HttpContext context,
        ThreadService threads)
    {
        List<Guid>? rootRunIds = null;
        if (runs is not null)
        {
            var named = runs.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
            rootRunIds = [.. named.Select(id => Guid.TryParse(id, out var parsed) ? parsed : Guid.Empty).Distinct()];
            if (rootRunIds.Contains(Guid.Empty) || rootRunIds.Count > ConversationPages.MostToolEventRuns)
            {
                return TypedResults.Problem(
                    title: $"runs is a comma-separated list of at most {ConversationPages.MostToolEventRuns} run ids.",
                    statusCode: StatusCodes.Status400BadRequest);
            }
        }

        var events = await threads.ListToolEvents(threadId, rootRunIds, context.RequestAborted);
        return events is null
            ? TypedResults.NotFound()
            : TypedResults.Ok(events.Select(stored => stored.ToResponse()).ToList());
    }

    private static async Task<Results<Accepted<SendMessageResponse>, NotFound, ForbidHttpResult, ProblemHttpResult>> Regenerate(
        Guid threadId,
        Guid messageId,
        HttpContext context,
        RunService runs)
    {
        var access = context.GetSpaceAccess();
        return Started(access, await runs.Regenerate(threadId, messageId, access.UserId, context.RequestAborted));
    }

    private static async Task<Results<Accepted<SendMessageResponse>, NotFound, ForbidHttpResult, ProblemHttpResult>> EditMessage(
        Guid threadId,
        Guid messageId,
        EditMessageRequest request,
        HttpContext context,
        RunService runs)
    {
        var access = context.GetSpaceAccess();
        return Started(access, await runs.Edit(threadId, messageId, request.Text ?? string.Empty, access.UserId, context.RequestAborted));
    }

    private static async Task<Results<Ok<ThreadSummary>, NotFound, ForbidHttpResult, ProblemHttpResult>> ClearContext(
        Guid threadId,
        HttpContext context,
        RunService runs) =>
        ContextAnswer(await runs.ClearContext(threadId, context.GetSpaceAccess().UserId, context.RequestAborted));

    private static async Task<Results<Ok<ThreadSummary>, NotFound, ForbidHttpResult, ProblemHttpResult>> RestoreContext(
        Guid threadId,
        HttpContext context,
        RunService runs) =>
        ContextAnswer(await runs.RestoreContext(threadId, context.GetSpaceAccess().UserId, context.RequestAborted));

    private static Results<Ok<ThreadSummary>, NotFound, ForbidHttpResult, ProblemHttpResult> ContextAnswer(ContextChange change) =>
        change.Outcome is MessageChangeOutcome.Done
            ? TypedResults.Ok(change.Thread!.ToSummary(null))
            : ChangeRefused<ThreadSummary>(new MessageChange(change.Outcome));

    private static async Task<Results<Created<ThreadSummary>, NotFound, ProblemHttpResult>> ForkConversation(
        Guid threadId,
        Guid messageId,
        HttpContext context,
        ConversationForks forks)
    {
        var access = context.GetSpaceAccess();
        var fork = await forks.Fork(threadId, messageId, access.UserId, context.RequestAborted);
        return fork.Outcome switch
        {
            ForkOutcome.Forked => TypedResults.Created($"/api/spaces/{access.SpaceId}/threads/{fork.Thread!.Id}", fork.Thread.ToSummary(null)),
            ForkOutcome.NotFound => TypedResults.NotFound(),
            ForkOutcome.Busy => TypedResults.Problem(
                title: "The bot is still writing this reply. Wait for it to finish, or stop it.",
                statusCode: StatusCodes.Status409Conflict),
            ForkOutcome.ReadOnly => TypedResults.Problem(title: RunService.HandoffIsReadOnly, statusCode: StatusCodes.Status409Conflict),
            ForkOutcome.BotUnavailable => TypedResults.Problem(
                title: "This bot is paused or removed, so it cannot answer.",
                statusCode: StatusCodes.Status409Conflict),
            _ => TypedResults.Problem(
                title: "There are no words or files up to this message to carry into a side chat.",
                statusCode: StatusCodes.Status400BadRequest),
        };
    }

    private static async Task<Results<Ok<DeletedMessagesResponse>, NotFound, ForbidHttpResult, ProblemHttpResult>> DeleteMessage(
        Guid threadId,
        Guid messageId,
        HttpContext context,
        RunService runs)
    {
        var change = await runs.DeleteMessage(threadId, messageId, context.GetSpaceAccess().UserId, context.RequestAborted);
        return change.Outcome is MessageChangeOutcome.Done
            ? TypedResults.Ok(new DeletedMessagesResponse(change.Ids ?? [], change.UndoUntil))
            : ChangeRefused<DeletedMessagesResponse>(change);
    }

    private static async Task<Results<NoContent, NotFound, ForbidHttpResult, ProblemHttpResult>> RestoreMessage(
        Guid threadId,
        Guid messageId,
        HttpContext context,
        RunService runs)
    {
        var change = await runs.RestoreMessage(threadId, messageId, context.GetSpaceAccess().UserId, context.RequestAborted);
        return change.Outcome is MessageChangeOutcome.Done ? TypedResults.NoContent() : ChangeRefused(change);
    }

    private static async Task<Results<Ok<MessageResponse>, NotFound, ForbidHttpResult, ProblemHttpResult>> ChangeMessage(
        Guid threadId,
        Guid messageId,
        ChangeMessageRequest request,
        HttpContext context,
        RunService runs)
    {
        var change = await runs.ChangeText(threadId, messageId, request.Text ?? string.Empty, request.Was, context.GetSpaceAccess().UserId, context.RequestAborted);
        return change.Outcome is MessageChangeOutcome.Done
            ? TypedResults.Ok(change.Message!.ToResponse())
            : ChangeRefused<MessageResponse>(change);
    }

    private static async Task<Results<Ok<List<ReactionSummary>>, NotFound, ProblemHttpResult>> ListReactions(
        Guid threadId,
        Guid messageId,
        HttpContext context,
        MessageReactionService reactions) =>
        await reactions.List(threadId, messageId, context.GetSpaceAccess().UserId, context.RequestAborted) is { } found
            ? TypedResults.Ok(found.ToList())
            : TypedResults.NotFound();

    private static async Task<Results<Ok<List<ReactionSummary>>, NotFound, ProblemHttpResult>> AddReaction(
        Guid threadId,
        Guid messageId,
        string key,
        HttpContext context,
        MessageReactionService reactions)
    {
        if (!ReactionKey.IsAccepted(key))
        {
            return UnknownReactionKey();
        }

        return ReactionAnswer(
            await reactions.Add(threadId, messageId, key, context.GetSpaceAccess().UserId, context.RequestAborted));
    }

    private static async Task<Results<Ok<List<ReactionSummary>>, NotFound, ProblemHttpResult>> RemoveReaction(
        Guid threadId,
        Guid messageId,
        string key,
        HttpContext context,
        MessageReactionService reactions)
    {
        if (!ReactionKey.IsAccepted(key))
        {
            return UnknownReactionKey();
        }

        return ReactionAnswer(
            await reactions.Remove(threadId, messageId, key, context.GetSpaceAccess().UserId, context.RequestAborted));
    }

    private static async Task<Results<NoContent, NotFound, ProblemHttpResult>> ShowVersion(
        Guid threadId,
        Guid messageId,
        HttpContext context,
        RunService runs)
    {
        var change = await runs.ShowVersion(threadId, messageId, context.GetSpaceAccess().UserId, context.RequestAborted);
        return change.Outcome switch
        {
            VersionOutcome.Shown => TypedResults.NoContent(),
            VersionOutcome.NotFound => TypedResults.NotFound(),
            _ => VersionProblem(change),
        };
    }

    private static async Task<Results<PushStreamHttpResult, NotFound, ProblemHttpResult>> ExportConversation(
        Guid threadId,
        string? format,
        HttpContext context,
        ConversationExporter exporter,
        ConversationExportLimiter limiter)
    {
        var chosen = format ?? ExportFormats.Markdown;

        if (chosen is not (ExportFormats.Markdown or ExportFormats.Json))
        {
            return TypedResults.Problem(
                title: $"format is '{ExportFormats.Markdown}' or '{ExportFormats.Json}'.",
                statusCode: StatusCodes.Status400BadRequest);
        }

        if (limiter.TryAcquire(context.GetSpaceAccess().UserId) is not { } lease)
        {
            return TypedResults.Problem(
                title: "Too many conversation exports are running at once. Try again shortly.",
                statusCode: StatusCodes.Status429TooManyRequests);
        }

        ConversationExportSession? session;

        try
        {
            session = await exporter.BeginExport(threadId, context.RequestAborted);
        }
        catch
        {
            lease.Dispose();
            throw;
        }

        if (session is null)
        {
            lease.Dispose();
            return TypedResults.NotFound();
        }

        context.Response.Headers.CacheControl = "no-store";
        context.Response.RegisterForDispose(lease);
        var contentType = chosen is ExportFormats.Json ? "application/json; charset=utf-8" : "text/markdown; charset=utf-8";
        return TypedResults.Stream(
            async output =>
            {
                using (lease)
                {
                    await exporter.WriteExport(session, chosen, output, context.RequestAborted);
                }
            },
            contentType,
            session.FileName(chosen));
    }

    private static async Task<Results<Accepted<SendMessageResponse>, NotFound, ProblemHttpResult>> PostMessage(
        Guid threadId,
        SendMessageRequest request,
        HttpContext context,
        RunService runs,
        RuleSuggestions suggestions)
    {
        if (request.WhenBusy is not (null or BusyModes.Steer or BusyModes.Queue))
        {
            return TypedResults.Problem(title: $"whenBusy is '{BusyModes.Steer}' or '{BusyModes.Queue}'.", statusCode: StatusCodes.Status400BadRequest);
        }

        if (request.Answer is not null && request.Quote is not null)
        {
            return TypedResults.Problem(title: "Only answer the fields shown on this card.", statusCode: StatusCodes.Status400BadRequest);
        }

        if (request.Answer is not null && (request.Text is not null || request.FileIds is not null))
        {
            return TypedResults.Problem(title: "Send a card answer by itself.", statusCode: StatusCodes.Status400BadRequest);
        }

        var access = context.GetSpaceAccess();
        var steer = request.WhenBusy is not BusyModes.Queue;
        var post = await runs.PostMessage(
            threadId,
            request.Text ?? string.Empty,
            request.FileIds ?? [],
            steer,
            access.UserId,
            context.RequestAborted,
            request.Answer,
            request.References,
            request.Quote);

        if (post.Problem is not PostProblem.None)
        {
            return post.Problem switch
            {
                PostProblem.NotFound => TypedResults.NotFound(),
                PostProblem.Invalid => TypedResults.Problem(title: post.Detail, statusCode: StatusCodes.Status400BadRequest),
                PostProblem.Closed => TypedResults.Problem(title: post.Detail, statusCode: StatusCodes.Status409Conflict),
                PostProblem.NotPrincipal => TypedResults.Problem(title: post.Detail, statusCode: StatusCodes.Status403Forbidden),
                PostProblem.ReadOnly => TypedResults.Problem(
                    title: RunService.HandoffIsReadOnly,
                    statusCode: StatusCodes.Status409Conflict),
                _ => throw new InvalidOperationException("Unknown post outcome."),
            };
        }

        var message = post.Message!.ToResponse();
        var briefs = await suggestions.Briefs(access.SpaceId, [post.Message!.Id], access.UserId, context.RequestAborted);
        message = message with
        {
            Suggestion = briefs.GetValueOrDefault(post.Message.Id),
            SteerableRunId = ThreadService.MayPromote(post.Message, access.UserId)
                && post.Run is { CancelRequestedAt: null } active && active.PrincipalUserId == access.UserId ? active.Id : null,
        };
        return TypedResults.Accepted(
            $"/api/spaces/{access.SpaceId}/runs/{post.Run!.Id}",
            new SendMessageResponse(message, post.Run.ToSummary()));
    }

    private static async Task<Results<Ok<MessageResponse>, NotFound, ForbidHttpResult, ProblemHttpResult>> SteerMessage(
        Guid threadId,
        Guid messageId,
        Guid runId,
        HttpContext context,
        RunService runs,
        RuleSuggestions suggestions)
    {
        var access = context.GetSpaceAccess();
        var steered = await runs.SteerMessage(threadId, messageId, runId, access.UserId, context.RequestAborted);

        if (steered.Outcome is not MessageSteerOutcome.Done)
        {
            return steered.Outcome switch
            {
                MessageSteerOutcome.NotFound => TypedResults.NotFound(),
                MessageSteerOutcome.Forbidden => TypedResults.Forbid(),
                MessageSteerOutcome.Conflict => TypedResults.Problem(
                    title: steered.Detail,
                    statusCode: StatusCodes.Status409Conflict),
                _ => throw new InvalidOperationException("Unknown steer outcome."),
            };
        }

        var stored = steered.Message!;
        var message = stored.ToResponse();
        var briefs = await suggestions.Briefs(access.SpaceId, [stored.Id], access.UserId, context.RequestAborted);
        return TypedResults.Ok(message with { Suggestion = briefs.GetValueOrDefault(stored.Id) });
    }

    #endregion

    #region Message Responses

    // What the reader sees of each message: the suggestion it carries for them, the schedule that sent it, whom its
    // run acts for, its versions, its reactions, and the outreach it carries when a bot wrote it on its own, each read
    // for these messages alone.
    private static async Task<List<MessageResponse>> Responses(
        IReadOnlyList<Message> messages,
        IReadOnlyDictionary<Guid, IReadOnlyList<Guid>> versions,
        HttpContext context,
        ThreadService threads,
        OutreachService outreach)
    {
        var access = context.GetSpaceAccess();
        var briefs = await threads.SuggestionBriefs(messages, access.UserId, context.RequestAborted);
        var crons = await threads.ListScheduleCrons(messages, context.RequestAborted);
        var principals = await threads.ListRunPrincipals(messages, context.RequestAborted);
        var steerable = await threads.SteerableRun(messages, access.UserId, context.RequestAborted);
        var reactions = await threads.ListReactions(messages, access.UserId, context.RequestAborted);
        var outreached = await outreach.ListForMessages(
            [.. messages.Where(message => message.Mark is not null).Select(message => message.Id)],
            context.RequestAborted);
        return
        [
            .. messages.Select(message =>
            {
                var said = outreached.GetValueOrDefault(message.Id);
                var response = message.ToResponse(
                    message.ScheduleId is { } scheduleId ? crons.GetValueOrDefault(scheduleId) : null,
                    message.RunId is { } runId && principals.TryGetValue(runId, out var principal) ? principal : null,
                    versions.GetValueOrDefault(message.Id));
                return response with
                {
                    Parts = said?.Approval is null ? response.Parts : OutreachService.DraftWords(response.Parts),
                    Suggestion = briefs.GetValueOrDefault(message.Id),
                    Reactions = reactions.GetValueOrDefault(message.Id) ?? [],
                    Outreach = said,
                    SteerableRunId = ThreadService.MayPromote(message, access.UserId) ? steerable : null,
                };
            }),
        ];
    }

    #endregion

    #region Versions

    private static Results<Accepted<SendMessageResponse>, NotFound, ForbidHttpResult, ProblemHttpResult> Started(SpaceAccess access, VersionChange change) =>
        change.Outcome switch
        {
            VersionOutcome.Queued => TypedResults.Accepted(
                $"/api/spaces/{access.SpaceId}/runs/{change.Run!.Id}",
                new SendMessageResponse(change.Message!.ToResponse(), change.Run.ToSummary())),
            VersionOutcome.NotFound => TypedResults.NotFound(),
            VersionOutcome.Forbidden => TypedResults.Forbid(),
            _ => VersionProblem(change),
        };

    private static Results<NoContent, NotFound, ForbidHttpResult, ProblemHttpResult> ChangeRefused(MessageChange change) =>
        change.Outcome switch
        {
            MessageChangeOutcome.NotFound => TypedResults.NotFound(),
            MessageChangeOutcome.Forbidden => TypedResults.Forbid(),
            _ => ChangeProblem(change),
        };

    private static Results<Ok<T>, NotFound, ForbidHttpResult, ProblemHttpResult> ChangeRefused<T>(MessageChange change) =>
        change.Outcome switch
        {
            MessageChangeOutcome.NotFound => TypedResults.NotFound(),
            MessageChangeOutcome.Forbidden => TypedResults.Forbid(),
            _ => ChangeProblem(change),
        };

    private static ProblemHttpResult ChangeProblem(MessageChange change) =>
        change.Outcome switch
        {
            MessageChangeOutcome.Busy => TypedResults.Problem(
                title: change.Detail ?? "The bot is working. Try again when it finishes.",
                statusCode: StatusCodes.Status409Conflict),
            MessageChangeOutcome.ReadOnly => TypedResults.Problem(title: RunService.HandoffIsReadOnly, statusCode: StatusCodes.Status409Conflict),
            MessageChangeOutcome.Changed or MessageChangeOutcome.Expired => TypedResults.Problem(title: change.Detail, statusCode: StatusCodes.Status409Conflict),
            _ => TypedResults.Problem(title: change.Detail, statusCode: StatusCodes.Status400BadRequest),
        };

    private static ProblemHttpResult VersionProblem(VersionChange change) =>
        change.Outcome switch
        {
            VersionOutcome.Busy => TypedResults.Problem(
                title: "The bot is still working in this conversation. Wait for it to finish, or stop it.",
                statusCode: StatusCodes.Status409Conflict),
            VersionOutcome.BotUnavailable => TypedResults.Problem(
                title: "This bot is paused or removed, so it cannot answer.",
                statusCode: StatusCodes.Status409Conflict),
            VersionOutcome.ReadOnly => TypedResults.Problem(
                title: RunService.HandoffIsReadOnly,
                statusCode: StatusCodes.Status409Conflict),
            _ => TypedResults.Problem(title: change.Detail, statusCode: StatusCodes.Status400BadRequest),
        };

    private static Results<Ok<List<ReactionSummary>>, NotFound, ProblemHttpResult> ReactionAnswer(ReactionChange change) =>
        change.Outcome switch
        {
            ReactionOutcome.Done => TypedResults.Ok(change.Reactions.ToList()),
            ReactionOutcome.NotFound => TypedResults.NotFound(),
            _ => TypedResults.Problem(
                title: "This message cannot take a reaction now.",
                statusCode: StatusCodes.Status409Conflict),
        };

    private static ProblemHttpResult UnknownReactionKey() => TypedResults.Problem(
        title: $"A reaction key is one of: {string.Join(", ", ReactionKey.All)}.",
        statusCode: StatusCodes.Status400BadRequest);

    #endregion
}
