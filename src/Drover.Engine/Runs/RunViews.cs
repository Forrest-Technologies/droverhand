namespace Drover.Engine.Runs;

/// <summary>Maps the engine's rows to what the API and the event log carry. Nothing here can reach a secret.</summary>
public static class RunViews
{
    #region Public Methods

    public static string ToWireName(this RunStatus status) => status.ToString().ToLowerInvariant();

    public static string ToWireName(this RunTrigger trigger) => trigger.ToString().ToLowerInvariant();

    public static RunSummary ToSummary(this Run run) =>
        new(
            run.Id,
            run.ThreadId,
            run.BotId,
            run.RootRunId,
            run.Status.ToWireName(),
            run.StatusReason,
            run.Error is { } error ? new RunProblem(error.Code, error.Message) : null,
            run.Attempt,
            run.LastEventSeq,
            run.Usage.ToTotals(),
            run.StartedAt,
            run.FinishedAt);

    public static UsageTotals ToTotals(this RunUsage usage) =>
        new(usage.InputTokens, usage.OutputTokens, usage.CachedTokens, usage.Cost);

    public static RunEventResponse ToResponse(this RunEvent stored) =>
        new(stored.Seq, stored.RunId, stored.Type, stored.Data.GetRawText(), stored.CreatedAt);

    public static BotSummary ToSummary(this Bot bot) =>
        new(
            bot.Id,
            bot.Name,
            bot.Handle,
            bot.Instructions,
            bot.ModelConnectionId,
            bot.Model,
            bot.Status.ToString().ToLowerInvariant(),
            bot.ParentBotId,
            bot.CreatedByBotId,
            bot.Avatar.ToBody());

    public static ThreadSummary ToSummary(this ChatThread thread, Guid? activeRunId, ThreadAttention? attention = null) =>
        new(
            thread.Id,
            thread.BotId,
            thread.Title,
            thread.AudienceUserId == Audience.Everyone,
            thread.LastActivityAt,
            activeRunId,
            thread.IsMain,
            attention,
            thread.ProjectId,
            thread.ContextFromPosition);

    public static ProjectSummary ToSummary(this Project project) =>
        new(project.Id, project.Name, project.Instructions, project.CreatedAt, project.UpdatedAt,
            project.Description, project.BotIds.Count == 0 ? null : project.BotIds);

    /// <summary>
    /// The message as the API returns it. <paramref name="scheduleCron"/> is the time of the schedule that sent it, while
    /// that schedule exists. <paramref name="runPrincipalUserId"/> is the person the run that wrote it acts for.
    /// </summary>
    public static MessageResponse ToResponse(
        this Message message,
        string? scheduleCron = null,
        Guid? runPrincipalUserId = null,
        IReadOnlyList<Guid>? versions = null) =>
        new(
            message.Id,
            message.ThreadId,
            message.Position,
            message.Role.ToString().ToLowerInvariant(),
            message.RunId,
            [.. message.Parts.SelectMany(ToResponses)],
            message.CreatedAt,
            message.Steers,
            message.Withheld,
            message.ScheduleId,
            message.ScheduleId is null ? null : scheduleCron,
            message.RunId is null ? RunService.HolderOfCopiedReply(message) : runPrincipalUserId,
            message.Model,
            versions,
            message.EditedAt is not null,
            message.Role is MessageRole.User ? message.AuthorUserId : null);

    /// <summary>What a message a bot wrote on its own stands at for the person it was written to.</summary>
    public static OutreachResponse ToResponse(this OutreachItem item) =>
        new(
            Words.Of(item.Kind),
            Words.Of(item.State),
            item.Feedback is { } feedback ? Words.Of(feedback) : null,
            item.DraftThreadId);

    /// <summary>A stored file as the API shows it.</summary>
    public static FileResponse ToResponse(this StoredFile file) =>
        new(file.Id, file.Name, file.ContentType, KindName(file.ContentType), file.Size, file.Width, file.Height, file.Preview, file.ReadingNote);

    /// <summary>A file shared in a project, as the API shows it.</summary>
    public static ProjectFileResponse ToProjectFileResponse(this StoredFile file) =>
        new(file.ToResponse(), file.ProjectId ?? Guid.Empty, file.CreatedAt);

    /// <summary>A file a person and a bot exchanged, as the API shows it.</summary>
    public static ExchangedFileResponse ToResponse(this ExchangedFile exchanged) =>
        new(
            exchanged.File.ToResponse(),
            exchanged.File.ThreadId ?? Guid.Empty,
            exchanged.File.MessageId ?? Guid.Empty,
            exchanged.InMainConversation,
            exchanged.File.CreatedByBotId is not null,
            exchanged.File.CreatedAt);

    #endregion

    #region Private Methods

    private static MessagePartResponse ToResponse(MessagePart part) => part switch
    {
        TextPart text => new("text") { Text = text.Text },
        QuotePart quote => new("quote")
        {
            QuotedMessageId = quote.MessageId,
            Author = quote.AuthorLabel,
            Text = quote.Excerpt,
            QuotedAuthorUserId = quote.AuthorUserId,
        },
        AnswerPart answer => new("answer")
        {
            Answer = new(answer.ToolCallId, answer.Choices, answer.Text, answer.Values, answer.OtherFields),
        },
        ReasoningPart reasoning => new("reasoning") { Text = reasoning.Text },
        SourcePart source => new("source") { Text = source.Title, Url = source.Url.AbsoluteUri },
        ToolCallPart call => new("tool_call") { ToolCallId = call.ToolCallId, ToolName = call.ToolName, Arguments = call.Arguments.GetRawText() },
        ToolResultPart result => new("tool_result") { ToolCallId = result.ToolCallId, Result = result.Result.GetRawText(), IsError = result.IsError },
        HandoffPart handoff => new("handoff")
        {
            Handoff = new HandoffPartResponse(
                handoff.ChildRunId,
                handoff.FromBotId,
                handoff.FromBotName,
                handoff.ToBotId,
                handoff.DelegationThreadId,
                handoff.Task,
                handoff.Outcome.ToString().ToLowerInvariant(),
                handoff.Answer,
                handoff.AnswerCut),
        },
        BotMentionPart mention => new("bot_mention") { BotMention = new(mention.BotId, mention.BotName) },
        ThreadReferencePart reference => new("thread_reference")
        {
            ThreadReference = new(reference.ThreadId, reference.Title, reference.Cut),
        },
        CallBodyPart body => new("call_body") { Text = body.Text },
        ImagePart image => new("image")
        {
            FileId = image.FileId,
            MediaType = image.MediaType,
            Text = image.AltText,
            File = new FileResponse(image.FileId, image.Name ?? "picture", image.MediaType, FileKinds.Image, image.Size, image.Width, image.Height, Caption: image.Caption),
        },
        FilePart file => new("file")
        {
            FileId = file.FileId,
            MediaType = file.MediaType,
            Text = file.Name,
            File = new FileResponse(file.FileId, file.Name, file.MediaType, KindName(file.MediaType), file.Size, Preview: file.Preview, Caption: file.Caption),
        },
        _ => new("unknown"),
    };

    private static IEnumerable<MessagePartResponse> ToResponses(MessagePart part)
    {
        yield return ToResponse(part);

        if (part is HandoffPart handoff)
        {
            yield return new("text") { Text = HandoffReference.PlainText(handoff) };
        }
    }

    private static string KindName(string contentType) => FileInspector.KindOf(contentType) switch
    {
        FileKind.Image => FileKinds.Image,
        FileKind.Text => FileKinds.Text,
        _ => FileKinds.Other,
    };

    #endregion
}
