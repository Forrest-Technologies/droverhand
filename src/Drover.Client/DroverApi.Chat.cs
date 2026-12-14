namespace Drover.Client;

/// <summary>Bots, threads, messages, and runs: what the chat screens call.</summary>
public sealed partial class DroverApi
{
    #region Bots

    public Task<List<BotSummary>> ListBots(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<List<BotSummary>>($"{Space(spaceId)}/bots", cancellationToken);

    public Task<BotSummary> GetBot(Guid spaceId, Guid botId, CancellationToken cancellationToken = default) =>
        Get<BotSummary>($"{Space(spaceId)}/bots/{botId}", cancellationToken);

    public Task<BotSummary> CreateBot(Guid spaceId, CreateBotRequest request, CancellationToken cancellationToken = default) =>
        Post<BotSummary>($"{Space(spaceId)}/bots", request, cancellationToken);

    #endregion

    #region Threads And Messages

    /// <summary>The caller's own unarchived threads across bots in the space, newest activity first.</summary>
    public Task<List<ThreadSummary>> ListOwnedThreads(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<List<ThreadSummary>>($"{Space(spaceId)}/threads", cancellationToken);

    /// <summary>The caller's threads with one bot, newest activity first.</summary>
    public Task<List<ThreadSummary>> ListThreads(Guid spaceId, Guid botId, CancellationToken cancellationToken = default) =>
        Get<List<ThreadSummary>>($"{Space(spaceId)}/bots/{botId}/threads", cancellationToken);

    /// <summary>One newest-first page of the caller's side chats with one bot.</summary>
    public Task<SideChatPage> ListSideChats(
        Guid spaceId,
        Guid botId,
        SideChatCursor? before = null,
        CancellationToken cancellationToken = default)
    {
        var path = $"{Space(spaceId)}/bots/{botId}/side-chats";
        if (before is not null)
        {
            var activity = Uri.EscapeDataString(before.LastActivityAt.ToString("O"));
            path = $"{path}?beforeActivityAt={activity}&beforeId={before.Id}";
        }

        return Get<SideChatPage>(path, cancellationToken);
    }

    public Task<ThreadSummary> CreateThread(Guid spaceId, Guid botId, string? title = null, CancellationToken cancellationToken = default) =>
        CreateThread(spaceId, botId, title, projectId: null, cancellationToken);

    public Task<ThreadSummary> CreateThread(
        Guid spaceId,
        Guid botId,
        string? title,
        Guid? projectId,
        CancellationToken cancellationToken = default) =>
        Post<ThreadSummary>($"{Space(spaceId)}/bots/{botId}/threads", new CreateThreadRequest(title, projectId), cancellationToken);

    /// <summary>Moves a conversation into a project of the same space, or out of its project when <paramref name="projectId"/> is null.</summary>
    public Task<ThreadSummary> SetThreadProject(
        Guid spaceId,
        Guid threadId,
        Guid? projectId,
        CancellationToken cancellationToken = default) =>
        Send<ThreadSummary>(HttpMethod.Put, $"{Space(spaceId)}/threads/{threadId}/project", new SetThreadProjectRequest(projectId), cancellationToken);

    /// <summary>
    /// The caller's one main thread with the bot, made the first time it is asked for. Asking again returns the same
    /// thread; every other thread with the bot is a side chat.
    /// </summary>
    public Task<ThreadSummary> OpenMainThread(Guid spaceId, Guid botId, CancellationToken cancellationToken = default) =>
        Send<ThreadSummary>(HttpMethod.Put, $"{Space(spaceId)}/bots/{botId}/main-thread", null, cancellationToken);

    /// <summary>One thread. <see cref="ThreadSummary.ActiveRunId"/> is the run to watch, if one is still working.</summary>
    public Task<ThreadSummary> GetThread(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        Get<ThreadSummary>($"{Space(spaceId)}/threads/{threadId}", cancellationToken);

    /// <summary>Permanently deletes a private side chat owned by the caller.</summary>
    public Task DeleteSideChat(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Delete, $"{Space(spaceId)}/threads/{threadId}", cancellationToken);

    /// <summary>
    /// The server's running summary of a main thread. <see cref="ConversationSummary.Text"/> is null until the first
    /// one is written, and always for a side chat.
    /// </summary>
    public Task<ConversationSummary> GetConversationSummary(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        Get<ConversationSummary>($"{Space(spaceId)}/threads/{threadId}/summary", cancellationToken);

    /// <summary>The models the conversation may answer with: the bot's own, the one chosen in its place, and the rest it may choose.</summary>
    public Task<ConversationModelChoice> GetConversationModels(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        Get<ConversationModelChoice>($"{Space(spaceId)}/threads/{threadId}/models", cancellationToken);

    /// <summary>The conversation's allowed models across every model connection in the space.</summary>
    public Task<ConversationModelChoice> GetConversationModelsAcrossConnections(
        Guid spaceId,
        Guid threadId,
        CancellationToken cancellationToken = default) =>
        Get<ConversationModelChoice>($"{Space(spaceId)}/threads/{threadId}/models?allConnections=true", cancellationToken);

    /// <summary>
    /// Makes the conversation answer with <paramref name="model"/> from its next run; null goes back to the bot's own.
    /// A model the bot may not use is refused with the reason.
    /// </summary>
    public Task<ConversationModelChoice> ChooseConversationModel(Guid spaceId, Guid threadId, string? model, CancellationToken cancellationToken = default) =>
        Send<ConversationModelChoice>(HttpMethod.Put, $"{Space(spaceId)}/threads/{threadId}/model", new ChooseModelRequest(model), cancellationToken);

    /// <summary>
    /// Makes the conversation answer through <paramref name="connectionId"/> with <paramref name="model"/>. Null
    /// values go back to the bot's own model.
    /// </summary>
    public Task<ConversationModelChoice> ChooseConversationModelAcrossConnections(
        Guid spaceId,
        Guid threadId,
        string? model,
        Guid? connectionId,
        CancellationToken cancellationToken = default) =>
        ChooseConversationModelAcrossConnections(spaceId, threadId, new ChooseModelRequest(model, connectionId), cancellationToken);

    /// <summary>
    /// Makes the conversation answer as <paramref name="request"/> says: the model, its connection, the reasoning
    /// effort and the web search together, never one without the others. Everything null goes back to the bot's own.
    /// </summary>
    public Task<ConversationModelChoice> ChooseConversationModelAcrossConnections(
        Guid spaceId,
        Guid threadId,
        ChooseModelRequest request,
        CancellationToken cancellationToken = default) =>
        Send<ConversationModelChoice>(
            HttpMethod.Put,
            $"{Space(spaceId)}/threads/{threadId}/model?allConnections=true",
            request,
            cancellationToken);

    /// <summary>
    /// The messages of the conversations the caller may read whose words match <paramref name="words"/>, best match
    /// first: their own and the ones shared with the space, or only their own with <paramref name="mineOnly"/>. Only the
    /// newest of those messages are searched: the answer carries the cursor that searches older ones, which goes in
    /// <paramref name="before"/>. Blank words, or more than the server allows, are refused.
    /// </summary>
    public Task<MessageSearchResult> SearchMessages(Guid spaceId, string words, SearchCursor? before = null, bool mineOnly = false, CancellationToken cancellationToken = default) =>
        Post<MessageSearchResult>($"{Space(spaceId)}/threads/search", new SearchMessagesRequest(words, before, mineOnly), cancellationToken);

    public Task<List<MessageResponse>> ListMessages(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        Get<List<MessageResponse>>($"{Space(spaceId)}/threads/{threadId}/messages", cancellationToken);

    /// <summary>
    /// One page of the conversation, oldest first: the newest one, with the messages still pending, or the one
    /// before the message <paramref name="before"/>. It holds at least <paramref name="limit"/> messages, up to what
    /// the server allows, and starts where a turn starts. Not found when <paramref name="before"/> has left the
    /// conversation.
    /// </summary>
    public Task<MessagePageResponse> ListMessagePage(
        Guid spaceId,
        Guid threadId,
        Guid? before,
        int limit,
        CancellationToken cancellationToken = default) =>
        Get<MessagePageResponse>(
            before is { } beforeId
                ? $"{Space(spaceId)}/threads/{threadId}/messages/page?before={beforeId}&limit={limit}"
                : $"{Space(spaceId)}/threads/{threadId}/messages/page?limit={limit}",
            cancellationToken);

    /// <summary>
    /// The conversation from the message <paramref name="from"/> on, with the messages still pending. Not found when
    /// that message has left the conversation.
    /// </summary>
    public Task<MessagePageResponse> ListMessagesFrom(Guid spaceId, Guid threadId, Guid from, CancellationToken cancellationToken = default) =>
        Get<MessagePageResponse>($"{Space(spaceId)}/threads/{threadId}/messages/page?from={from}", cancellationToken);

    /// <summary>
    /// The conversation from the turn the message <paramref name="around"/> stands in on, with the messages still
    /// pending. Not found when that message is not in the conversation shown.
    /// </summary>
    public Task<MessagePageResponse> ListMessagesAround(Guid spaceId, Guid threadId, Guid around, CancellationToken cancellationToken = default) =>
        Get<MessagePageResponse>($"{Space(spaceId)}/threads/{threadId}/messages/page?around={around}", cancellationToken);

    /// <summary>
    /// The tool events of the thread's runs, each run's oldest first, already redacted. Feed them to
    /// <see cref="ToolHistory.From"/> to show past tool calls as they were shown live.
    /// </summary>
    public Task<List<RunEventResponse>> ListToolEvents(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        Get<List<RunEventResponse>>($"{Space(spaceId)}/threads/{threadId}/tool-events", cancellationToken);

    /// <summary>
    /// <see cref="ListToolEvents(Guid, Guid, CancellationToken)"/> for the root runs named alone, and the work they
    /// handed down. At most <see cref="ConversationPages.MostToolEventRuns"/> runs are named in one request.
    /// </summary>
    public Task<List<RunEventResponse>> ListToolEvents(
        Guid spaceId,
        Guid threadId,
        IReadOnlyCollection<Guid> rootRunIds,
        CancellationToken cancellationToken = default) =>
        Get<List<RunEventResponse>>(
            $"{Space(spaceId)}/threads/{threadId}/tool-events?runs={string.Join(',', rootRunIds)}",
            cancellationToken);

    /// <summary>
    /// The conversation as a file to keep, exactly as the server wrote it: <see cref="ExportFormats.Markdown"/> to
    /// read, or <see cref="ExportFormats.Json"/>, the versioned <see cref="ConversationExport"/>. The name is the one
    /// the server gave it.
    /// </summary>
    public async Task<ConversationFile> ExportConversation(
        Guid spaceId,
        Guid threadId,
        string format,
        CancellationToken cancellationToken = default)
    {
        using var response = await Get(
            $"{Space(spaceId)}/threads/{threadId}/export?format={Uri.EscapeDataString(format)}",
            cancellationToken);
        await response.ThrowIfRefused(cancellationToken);
        var headers = response.Content.Headers;
        var name = headers.ContentDisposition?.FileNameStar ?? headers.ContentDisposition?.FileName?.Trim('"');
        return new ConversationFile(
            string.IsNullOrWhiteSpace(name) ? $"conversation.{(format is ExportFormats.Json ? "json" : "md")}" : name,
            headers.ContentType?.MediaType ?? "text/plain",
            await response.Content.ReadAsStringAsync(cancellationToken));
    }

    /// <summary>
    /// Stores the message and returns the run that answers it. It is never refused because the bot is still working:
    /// then the message comes back pending (no position) with the run under way, and <paramref name="whenBusy"/>
    /// says whether it steers that run at its next step (<see cref="BusyModes.Steer"/>, the default) or waits for it
    /// to end (<see cref="BusyModes.Queue"/>). The run's events say when it is delivered. <paramref name="fileIds"/> are
    /// files uploaded with <see cref="UploadFile"/> for this message.
    /// </summary>
    public Task<SendMessageResponse> SendMessage(
        Guid spaceId,
        Guid threadId,
        string text,
        string? whenBusy = null,
        IReadOnlyList<Guid>? fileIds = null,
        QuoteRequest? quote = null,
        CancellationToken cancellationToken = default) =>
        Post<SendMessageResponse>(
            $"{Space(spaceId)}/threads/{threadId}/messages",
            new SendMessageRequest(text, whenBusy, fileIds is { Count: > 0 } ? fileIds : null, Quote: quote),
            cancellationToken);

    /// <summary>Sends a card's answer. The server writes the words from the stored card.</summary>
    public Task<SendMessageResponse> SendMessage(Guid spaceId, Guid threadId, CardAnswer answer, CancellationToken cancellationToken = default) =>
        Post<SendMessageResponse>(
            $"{Space(spaceId)}/threads/{threadId}/messages",
            new SendMessageRequest(null, Answer: answer),
            cancellationToken);

    /// <summary>Changes a queued message to steer the named active run at its next step.</summary>
    public Task<MessageResponse> SteerMessage(
        Guid spaceId,
        Guid threadId,
        Guid messageId,
        Guid runId,
        CancellationToken cancellationToken = default) =>
        Post<MessageResponse>(
            $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/steer?runId={runId}",
            null,
            cancellationToken);

    /// <summary>
    /// Answers again the person's message that <paramref name="replyId"/>, a bot's reply, answers. The reply and what
    /// followed it are kept as the earlier version. Returns that message and the new run. Throws
    /// <see cref="DroverApiException"/> with 409 while the bot works on the thread, and 403 for someone else's message.
    /// </summary>
    public Task<SendMessageResponse> RegenerateReply(Guid spaceId, Guid threadId, Guid replyId, CancellationToken cancellationToken = default) =>
        Post<SendMessageResponse>($"{Space(spaceId)}/threads/{threadId}/messages/{replyId}/regenerate", null, cancellationToken);

    /// <summary>
    /// Stores <paramref name="text"/> as a new version of the person's own message and answers it with a new run.
    /// The message and what followed it are kept as the earlier version.
    /// </summary>
    public Task<SendMessageResponse> EditMessage(Guid spaceId, Guid threadId, Guid messageId, string text, CancellationToken cancellationToken = default) =>
        Post<SendMessageResponse>($"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/edit", new EditMessageRequest(text), cancellationToken);

    /// <summary>
    /// Clears the conversation's context: the messages stay, and from now on the bot is given nothing said up to this
    /// point. Throws <see cref="DroverApiException"/> with 409 while the bot works on the thread.
    /// </summary>
    public Task<ThreadSummary> ClearConversationContext(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        Post<ThreadSummary>($"{Space(spaceId)}/threads/{threadId}/context/clear", null, cancellationToken);

    /// <summary>Gives the bot the whole conversation again after its context was cleared.</summary>
    public Task<ThreadSummary> RestoreConversationContext(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        Post<ThreadSummary>($"{Space(spaceId)}/threads/{threadId}/context/restore", null, cancellationToken);

    /// <summary>
    /// Starts a side chat with the same bot, private to the caller, that holds what was said up to and including the
    /// message: the words and files, without the tool work behind a reply. The conversation forked from is unchanged.
    /// Throws <see cref="DroverApiException"/> with 409 while the reply is still being written.
    /// </summary>
    public Task<ThreadSummary> ForkConversation(Guid spaceId, Guid threadId, Guid messageId, CancellationToken cancellationToken = default) =>
        Post<ThreadSummary>($"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/fork", null, cancellationToken);

    /// <summary>
    /// Deletes a message of the person's, or a reply written for them with the messages of its run. The answer says
    /// until when it can be put back with <see cref="RestoreMessage"/>. Throws <see cref="DroverApiException"/> with
    /// 409 while the bot works on the thread, and 403 for someone else's message.
    /// </summary>
    public Task<DeletedMessagesResponse> DeleteMessage(Guid spaceId, Guid threadId, Guid messageId, CancellationToken cancellationToken = default) =>
        Send<DeletedMessagesResponse>(HttpMethod.Delete, $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}", null, cancellationToken);

    /// <summary>Puts back a message deleted a moment ago. Throws with 409 once the window has passed or the conversation moved on.</summary>
    public Task RestoreMessage(Guid spaceId, Guid threadId, Guid messageId, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Post, $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/restore", null, cancellationToken);

    /// <summary>
    /// Rewrites the words of a reply in place, with no new version and no new run. <paramref name="was"/> is the text
    /// that was seen; a different text now is a 409.
    /// </summary>
    public Task<MessageResponse> ChangeMessage(Guid spaceId, Guid threadId, Guid messageId, string text, string? was, CancellationToken cancellationToken = default) =>
        Send<MessageResponse>(HttpMethod.Put, $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}", new ChangeMessageRequest(text, was), cancellationToken);

    /// <summary>
    /// Adds the signed-in person's reaction with <paramref name="key"/> to a shown message, or leaves it as it is
    /// when already there. Returns how each reaction key stands on the message now.
    /// </summary>
    public Task<List<ReactionSummary>> React(Guid spaceId, Guid threadId, Guid messageId, string key, CancellationToken cancellationToken = default) =>
        Send<List<ReactionSummary>>(
            HttpMethod.Put,
            $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/reactions/{Uri.EscapeDataString(key)}",
            null,
            cancellationToken);

    /// <summary>Removes the signed-in person's own reaction with <paramref name="key"/>, and returns what remains.</summary>
    public Task<List<ReactionSummary>> Unreact(Guid spaceId, Guid threadId, Guid messageId, string key, CancellationToken cancellationToken = default) =>
        Send<List<ReactionSummary>>(
            HttpMethod.Delete,
            $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/reactions/{Uri.EscapeDataString(key)}",
            null,
            cancellationToken);

    /// <summary>How each reaction key stands on one message, and whether the signed-in person is one of them.</summary>
    public Task<List<ReactionSummary>> ListReactions(Guid spaceId, Guid threadId, Guid messageId, CancellationToken cancellationToken = default) =>
        Get<List<ReactionSummary>>($"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/reactions", cancellationToken);

    /// <summary>
    /// Shows <paramref name="messageId"/>, one of the <see cref="MessageResponse.Versions"/> of its place, with what
    /// followed it. List the messages again to read the conversation it shows.
    /// </summary>
    public Task ShowMessageVersion(Guid spaceId, Guid threadId, Guid messageId, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Post, $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/show", null, cancellationToken);

    /// <summary>
    /// Marks the thread seen by the signed-in person as far as its newest message. Their other screens hear
    /// <see cref="UserSignalKinds.ThreadSeen"/>.
    /// </summary>
    public Task MarkThreadSeen(Guid spaceId, Guid threadId, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Put, $"{Space(spaceId)}/threads/{threadId}/seen", null, cancellationToken);

    #endregion

    #region Runs

    public Task<RunSummary> GetRun(Guid spaceId, Guid runId, CancellationToken cancellationToken = default) =>
        Get<RunSummary>($"{Space(spaceId)}/runs/{runId}", cancellationToken);

    /// <summary>
    /// A page of the space's root runs the signed-in person may see, newest first. Pass the previous page's
    /// <see cref="RunPage.Next"/> as <paramref name="after"/>. <paramref name="outcome"/> and <paramref name="started"/>
    /// are wire names. <paramref name="waitingForMe"/> keeps runs that have a call this person may answer.
    /// </summary>
    public Task<RunPage> ListRuns(
        Guid spaceId,
        Guid? after = null,
        Guid? botId = null,
        string? outcome = null,
        string? started = null,
        bool waitingForMe = false,
        CancellationToken cancellationToken = default)
    {
        List<string> query = [];

        if (after is { } cursor)
        {
            query.Add($"after={cursor}");
        }

        if (botId is { } bot)
        {
            query.Add($"botId={bot}");
        }

        if (!string.IsNullOrEmpty(outcome))
        {
            query.Add($"outcome={Uri.EscapeDataString(outcome)}");
        }

        if (!string.IsNullOrEmpty(started))
        {
            query.Add($"started={Uri.EscapeDataString(started)}");
        }

        if (waitingForMe)
        {
            query.Add("waitingForMe=true");
        }

        var path = $"{Space(spaceId)}/runs";
        return Get<RunPage>(query.Count == 0 ? path : $"{path}?{string.Join('&', query)}", cancellationToken);
    }

    /// <summary>
    /// A page of calls waiting for the signed-in person, oldest wait first. Pass the previous page's
    /// <see cref="WaitingPage.Next"/> as <paramref name="after"/>. Only calls they may answer.
    /// </summary>
    public Task<WaitingPage> ListWaiting(Guid spaceId, string? after = null, CancellationToken cancellationToken = default)
    {
        var path = $"{Space(spaceId)}/runs/waiting";
        return Get<WaitingPage>(after is { Length: > 0 } cursor ? $"{path}?after={Uri.EscapeDataString(cursor)}" : path, cancellationToken);
    }

    public Task<RunSummary> CancelRun(Guid spaceId, Guid runId, CancellationToken cancellationToken = default) =>
        Post<RunSummary>($"{Space(spaceId)}/runs/{runId}/cancel", null, cancellationToken);

    /// <summary>
    /// Starts a new run from the message a failed run answered, and returns it. Throws <see cref="DroverApiException"/>
    /// with 409 when the run cannot be tried again: something came after it, or the bot cannot answer.
    /// </summary>
    public Task<RunSummary> RetryRun(Guid spaceId, Guid runId, CancellationToken cancellationToken = default) =>
        Post<RunSummary>($"{Space(spaceId)}/runs/{runId}/retry", null, cancellationToken);

    /// <summary>Tells the server the person found a message the bot wrote on its own useful, or wanted less of that. A null answer takes it back.</summary>
    public Task<OutreachResponse> GiveOutreachFeedback(
        Guid spaceId,
        Guid threadId,
        Guid messageId,
        string? feedback,
        CancellationToken cancellationToken = default) =>
        Send<OutreachResponse>(
            HttpMethod.Put,
            $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/outreach/feedback",
            new OutreachFeedbackRequest(feedback),
            cancellationToken);

    /// <summary>Puts a message the bot wrote on its own down, and with <paramref name="stopReminding"/> mutes its topic.</summary>
    public Task<OutreachResponse> DismissOutreach(
        Guid spaceId,
        Guid threadId,
        Guid messageId,
        bool stopReminding,
        CancellationToken cancellationToken = default) =>
        Post<OutreachResponse>(
            $"{Space(spaceId)}/threads/{threadId}/messages/{messageId}/outreach/dismiss",
            new OutreachDismissRequest(stopReminding),
            cancellationToken);

    /// <summary>
    /// Answers a tool call that waits for approval (<see cref="ToolCallView.State"/> is awaiting_approval). The
    /// reason is told to the bot when the call is denied. Throws <see cref="DroverApiException"/> with 409 when the
    /// call was already answered.
    /// </summary>
    public Task<RunSummary> DecideToolCall(
        Guid spaceId,
        Guid toolCallId,
        bool approved,
        string? reason = null,
        CancellationToken cancellationToken = default) =>
        Post<RunSummary>($"{Space(spaceId)}/tool-calls/{toolCallId}/decision", new ToolDecisionRequest(approved, reason), cancellationToken);

    /// <summary>
    /// Records that this person took over the bot's screen because the call asked them to. Throws
    /// <see cref="DroverApiException"/> with 403 for a member who does not use the bot's screens, and 409 when the call
    /// no longer waits.
    /// </summary>
    public Task<RunSummary> TakeOverScreen(Guid spaceId, Guid toolCallId, CancellationToken cancellationToken = default) =>
        Post<RunSummary>($"{Space(spaceId)}/tool-calls/{toolCallId}/takeover", null, cancellationToken);

    /// <summary>
    /// Hands the bot's screen back after the call asked for a person: done, or could not with an optional line the bot
    /// reads. Throws <see cref="DroverApiException"/> with 409 when the call was already answered.
    /// </summary>
    public Task<RunSummary> HandBackScreen(
        Guid spaceId,
        Guid toolCallId,
        bool done,
        string? note = null,
        CancellationToken cancellationToken = default) =>
        Post<RunSummary>($"{Space(spaceId)}/tool-calls/{toolCallId}/handback", new ToolHandbackRequest(done, note), cancellationToken);

    /// <summary>
    /// The events of a run, from after <paramref name="afterSeq"/> to its end, each once and in order. The stream
    /// reconnects by itself with the last number it saw, so a dropped connection or a restarted server loses
    /// nothing and repeats nothing. It ends when the run does. Feed each event to <see cref="RunReducer.Apply(RunView, RunEventResponse)"/>.
    /// <paramref name="dropped"/> hears why a connection was lost, so a screen can say it is reconnecting, and
    /// <paramref name="connected"/> hears each time the stream is through, so it can stop saying so.
    /// </summary>
    public IAsyncEnumerable<RunEventResponse> WatchRun(
        Guid spaceId,
        Guid runId,
        long afterSeq = 0,
        Action<Exception>? dropped = null,
        Action? connected = null,
        CancellationToken cancellationToken = default) =>
        new RunEventReader(http, $"{Space(spaceId)}/runs/{runId}", runId, presence, dropped, connected, timeProvider)
            .Read(afterSeq, cancellationToken);

    /// <summary>
    /// Signals for the signed-in person in one space: a thread changed, a run finished, an approval is waiting.
    /// They are hints with no replay: on <see cref="UserSignalKinds.Reconnected"/>, fetch the lists again. Runs
    /// until cancelled.
    /// </summary>
    public IAsyncEnumerable<UserSignal> WatchSignals(Guid spaceId, Action<Exception>? dropped = null, CancellationToken cancellationToken = default) =>
        new SignalReader(http, $"{Space(spaceId)}/stream", presence, dropped, timeProvider)
            .Read(cancellationToken);

    #endregion
}


/// <summary>A conversation as a file: the name to save it under, its media type, and its text.</summary>
public sealed record ConversationFile(string Name, string MediaType, string Text);
