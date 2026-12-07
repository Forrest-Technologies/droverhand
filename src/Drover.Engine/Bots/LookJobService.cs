namespace Drover.Engine.Bots;

/// <summary>
/// Starts, shows, accepts and discards the look job of a bot. Starting stores the request and hands the work to
/// the worker, so the answer comes back at once and the look is made whether or not anyone is watching. Accepting
/// makes the finished sheet and its still picture the bot's look. Until then the bot is unchanged.
/// </summary>
public sealed class LookJobService(
    TenantScope scope,
    TenantContext tenant,
    BotRepository bots,
    FileRepository files,
    LookJobRepository jobs,
    BotLookGenerationService generation,
    BotAvatarService avatars,
    BotService botService,
    LookJobRunner runner,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time,
    ILogger<LookJobService> logger)
{
    #region Private Fields

    // The worker moves a job on at every step, and one model call is the longest wait between two steps. A working
    // job no process holds that has stood still this long was lost with the server that was making it.
    private static readonly TimeSpan lostAfter = TimeSpan.FromMinutes(10);

    #endregion

    #region Public Methods

    public async Task<(LookJobBody? Job, string? Problem)> Start(
        Guid botId,
        StartLookJobRequest request,
        Guid userId,
        CancellationToken cancellationToken)
    {
        var spaceId = tenant.SpaceId ?? throw new InvalidOperationException("A look job needs a space.");
        var description = request.Description?.Trim() ?? string.Empty;
        if (Refusal(description, request) is { } refusal)
        {
            return (null, refusal);
        }

        var (model, modelProblem) = await generation.FindModel(botId, request.ConnectionId, request.Model, cancellationToken);
        if (model is null)
        {
            return (null, modelProblem);
        }

        var (sourceId, ownsSource, pictureProblem) = await Source(botId, request, spaceId, userId, cancellationToken);
        if (pictureProblem is not null)
        {
            return (null, pictureProblem);
        }

        var job = new LookJob
        {
            SpaceId = spaceId,
            BotId = botId,
            StartedByUserId = userId,
            Status = LookJobStatuses.Working,
            Step = LookJobSteps.Waiting,
            Description = description,
            SourceFileId = sourceId,
            OwnsSource = ownsSource,
            ModelConnectionId = model.ConnectionId,
            Model = model.Model,
            CreatedAt = time.GetUtcNow(),
            UpdatedAt = time.GetUtcNow(),
        };
        LookJob? replaced;
        await using (var work = await scope.Begin(cancellationToken))
        {
            if (await bots.FindBot(botId, cancellationToken) is null)
            {
                return (null, "Bot not found.");
            }

            replaced = await jobs.TakeForBot(botId, cancellationToken);
            jobs.Add(job);
            await work.Commit(cancellationToken);
        }

        if (replaced is not null)
        {
            runner.Cancel(replaced.Id);
            await RemoveFiles(replaced, keep: sourceId, cancellationToken);
        }

        runner.Enqueue(new LookJobTicket(spaceId, userId, botId, job.Id));
        logger.LogInformation("Look job {JobId} started for bot {BotId} with {Model}", job.Id, botId, model.Model);
        return (ToBody(job), null);
    }

    /// <summary>The bot's job as it stands, or null when it has none.</summary>
    public async Task<LookJobBody?> Find(Guid botId, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var job = await jobs.FindForBot(botId, cancellationToken);
        if (job is { Status: LookJobStatuses.Working }
            && !runner.Holds(job.Id)
            && time.GetUtcNow() - job.UpdatedAt > lostAfter
            && await jobs.GetForUpdate(job.Id, cancellationToken) is { Status: LookJobStatuses.Working } lost)
        {
            lost.Status = LookJobStatuses.Failed;
            lost.Problem = LookWords.Lost;
            lost.UpdatedAt = time.GetUtcNow();
            job = lost;
        }

        await work.Commit(cancellationToken);
        return job is null ? null : ToBody(job);
    }

    public async Task<(BotDetail? Detail, string? Problem)> Accept(Guid botId, Guid userId, CancellationToken cancellationToken)
    {
        LookJob? job;
        BotAvatar before;
        BotChange change;
        await using (var work = await scope.Begin(cancellationToken))
        {
            job = await jobs.GetForBotForUpdate(botId, cancellationToken);
            if (job is null || await botService.FindBotView(botId, cancellationToken) is not { } current)
            {
                return (null, job is null ? "This look is no longer waiting. Make it again." : "Bot not found.");
            }

            if (job is not { Status: LookJobStatuses.Ready, SheetFileId: { } sheetId, StillFileId: { } stillId, Sheet: { } sheet })
            {
                return (null, "The look is not ready yet.");
            }

            before = current.Bot.Avatar;
            var request = new UpdateBotRequest(
                null,
                null,
                new BotAvatarBody(before.Emoji, stillId, sheetId, sheet.ToBody()),
                null,
                null,
                null,
                null,
                null,
                null,
                null,
                null,
                null,
                null);
            change = await botService.Update(botId, request.ToEdit(current), AuditActor.Person(userId), cancellationToken);
            if (change.Problem is not null || change.View is null)
            {
                return (null, change.Problem ?? "Bot not found.");
            }

            jobs.Remove(job);
            await work.Commit(cancellationToken);
        }

        // The files the bot showed before, and the picture the job was made from, are removed only when nothing
        // shows them any more: RemoveUpload refuses a file a bot's look still names.
        Guid?[] unused = [before.FileId, before.SheetFileId, job.OwnsSource ? job.SourceFileId : null];
        foreach (var fileId in unused.OfType<Guid>())
        {
            await avatars.RemoveUpload(botId, fileId, CancellationToken.None);
        }

        logger.LogInformation("Look job {JobId} accepted for bot {BotId}", job.Id, botId);
        return (change.View.ToDetail(), null);
    }

    /// <summary>Stops the bot's job and removes what it made. False when the bot has no job.</summary>
    public async Task<bool> Discard(Guid botId, CancellationToken cancellationToken)
    {
        LookJob? job;
        await using (var work = await scope.Begin(cancellationToken))
        {
            job = await jobs.TakeForBot(botId, cancellationToken);
            await work.Commit(cancellationToken);
        }

        if (job is null)
        {
            return false;
        }

        runner.Cancel(job.Id);
        await RemoveFiles(job, keep: null, cancellationToken);
        return true;
    }

    #endregion

    #region Private Methods

    private string? Refusal(string description, StartLookJobRequest request)
    {
        if (!deployment.Value.Rules.AllowImageGeneration)
        {
            return "This server does not allow generating pictures.";
        }

        if (description.Length > BotLookGenerationService.MaxDescriptionCharacters)
        {
            return $"Write a description of up to {BotLookGenerationService.MaxDescriptionCharacters} characters.";
        }

        if (RealPersonLook.Refuses(description))
        {
            return "DroverHand cannot generate a likeness of a real, named person. Describe a made-up person or character.";
        }

        return description.Length == 0 && string.IsNullOrWhiteSpace(request.Picture) && request.PictureFileId is null
            ? "Describe the character, or choose a picture to make the look from."
            : null;
    }

    private async Task<(Guid? FileId, bool Owned, string? Problem)> Source(
        Guid botId,
        StartLookJobRequest request,
        Guid spaceId,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (!string.IsNullOrWhiteSpace(request.Picture))
        {
            var buffer = new byte[request.Picture.Length];
            if (!Convert.TryFromBase64String(request.Picture, buffer, out var written))
            {
                return (null, false, "Choose a picture for the look.");
            }

            var clean = AvatarImage.Clean(buffer.AsMemory(0, written), deployment.Value.Rules.MaxFileBytes);
            if (clean.Bytes is not { } bytes)
            {
                return (null, false, clean.Refusal);
            }

            var stored = await avatars.StorePicture(botId, bytes, clean.Edge, spaceId, userId, cancellationToken);
            return stored.File is { } file
                ? (file.Id, true, null)
                : (null, false, stored.Problem is FileProblem.NotFound ? "Bot not found." : stored.Detail);
        }

        if (request.PictureFileId is not { } fileId)
        {
            return (null, false, null);
        }

        await using var work = await scope.Begin(cancellationToken);
        var picture = await files.FindFile(fileId, cancellationToken);
        await work.Commit(cancellationToken);
        return picture is { BotId: not null, Width: { } width, Height: { } height, ContentType: "image/png" or "image/jpeg" or "image/webp" }
            && width == height
            ? (fileId, false, null)
            : (null, false, "Choose a square picture of a bot in this space for the look.");
    }

    private async Task RemoveFiles(LookJob job, Guid? keep, CancellationToken cancellationToken)
    {
        Guid?[] made = [job.SheetFileId, job.StillFileId, job.OwnsSource ? job.SourceFileId : null];
        foreach (var fileId in made.OfType<Guid>().Where(fileId => fileId != keep))
        {
            await avatars.RemoveUpload(job.BotId, fileId, cancellationToken);
        }
    }

    private static LookJobBody ToBody(LookJob job) =>
        new(job.Id, job.Status, job.Step, job.CreatedAt)
        {
            Problem = job.Problem,
            Note = job.Note,
            SheetFileId = job.Status == LookJobStatuses.Ready ? job.SheetFileId : null,
            Sheet = job.Status == LookJobStatuses.Ready ? job.Sheet?.ToBody() : null,
            PictureFileId = job.Status == LookJobStatuses.Ready ? job.StillFileId : null,
        };

    #endregion
}
