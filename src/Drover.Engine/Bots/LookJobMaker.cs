namespace Drover.Engine.Bots;

/// <summary>
/// Does the work of one look job, in the worker's own scope. It asks the image model for one picture of the
/// character in nine poses, cuts the poses out, and builds every state from them. When the model cannot keep a
/// picture, or does not draw usable poses twice, a look made from a picture falls back to moving that picture, so a
/// person always gets a look that is one consistent character. No tenant scope is held while a model draws.
/// </summary>
public sealed class LookJobMaker(
    TenantScope scope,
    TenantContext tenant,
    LookJobRepository jobs,
    FileRepository files,
    IFileStore store,
    BotLookGenerationService generation,
    BotAvatarService avatars,
    PolicyService policies,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time,
    ILogger<LookJobMaker> logger)
{
    #region Constants

    private const int DrawingAttempts = 2;

    #endregion

    #region Properties

    private int MaxFileBytes => deployment.Value.Rules.MaxFileBytes;

    #endregion

    #region Public Methods

    public async Task Make(LookJobTicket ticket, CancellationToken cancellationToken)
    {
        if (await Read(ticket, cancellationToken) is not { } plan)
        {
            return;
        }

        var (model, modelProblem) = await generation.FindModel(
            ticket.BotId,
            plan.Job.ModelConnectionId,
            plan.Job.Model,
            cancellationToken);
        if (model is null)
        {
            await Fail(ticket.JobId, modelProblem ?? "Choose an available image model.", cancellationToken);
            return;
        }

        var (poses, note, problem) = plan.Picture is { } picture && !model.KeepsPicture
            ? (PoseSheet.FromPicture(picture, plan.Edge), LookWords.OnlyMoves(model.DisplayName), null)
            : await Draw(ticket, plan, cancellationToken);
        using (poses)
        {
            if (poses is null)
            {
                await Fail(ticket.JobId, problem ?? "The picture could not be read. Choose another.", cancellationToken);
                return;
            }

            if (!await Move(ticket.JobId, LookJobSteps.Building, cancellationToken))
            {
                return;
            }

            await Keep(ticket, poses, plan.MaxFrames, note, cancellationToken);
        }
    }

    /// <summary>
    /// Marks the job failed with a sentence a person can act on. A job that is gone stays gone, and one that is
    /// finished stays finished.
    /// </summary>
    public async Task Fail(Guid jobId, string problem, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        if (await jobs.GetForUpdate(jobId, cancellationToken) is { Status: LookJobStatuses.Working } job)
        {
            job.Status = LookJobStatuses.Failed;
            job.Problem = problem.Length > 500 ? problem[..500] : problem;
            job.UpdatedAt = time.GetUtcNow();
            await work.Commit(cancellationToken);
        }
    }

    #endregion

    #region Private Methods

    private async Task<Plan?> Read(LookJobTicket ticket, CancellationToken cancellationToken)
    {
        var spaceId = tenant.SpaceId ?? throw new InvalidOperationException("A look job needs a space.");
        LookJob? job;
        StoredFile? source = null;
        int edge;
        int maxFrames;
        await using (var work = await scope.Begin(cancellationToken))
        {
            job = await jobs.FindForBot(ticket.BotId, cancellationToken);
            if (job is null || job.Id != ticket.JobId || job.Status != LookJobStatuses.Working)
            {
                return null;
            }

            if (job.SourceFileId is { } sourceId)
            {
                source = await files.FindFile(sourceId, cancellationToken);
            }

            edge = Math.Max(1, Math.Min(BotPicture.Edge, await policies.GetMaxLookFrameEdgePixels(spaceId, cancellationToken)));
            maxFrames = await policies.GetMaxLookFramesPerState(spaceId, cancellationToken);
            await work.Commit(cancellationToken);
        }

        if (job.SourceFileId is null)
        {
            return new Plan(job, null, edge, maxFrames);
        }

        if (source is null || await ReadBytes(spaceId, source, cancellationToken) is not { } bytes)
        {
            await Fail(job.Id, "DroverHand could not read this picture. Choose another.", cancellationToken);
            return null;
        }

        return new Plan(job, bytes, edge, maxFrames);
    }

    private async Task<byte[]?> ReadBytes(Guid spaceId, StoredFile file, CancellationToken cancellationToken)
    {
        await using var content = await store.Open(spaceId, file.StorageKey, cancellationToken);
        if (content is null || file.Size > MaxFileBytes)
        {
            return null;
        }

        using var held = new MemoryStream();
        await content.CopyToAsync(held, cancellationToken);
        return held.ToArray();
    }

    // One picture holds all nine poses, so the model draws one character. A sheet that cannot be read is asked for
    // once more; a provider's refusal is not, because asking again would only spend again.
    private async Task<(LookPoses? Poses, string? Note, string? Problem)> Draw(
        LookJobTicket ticket,
        Plan plan,
        CancellationToken cancellationToken)
    {
        var key = KeyFor(plan);
        var prompt = LookPrompts.PoseSheet(plan.Job.Description, plan.Picture is not null, key);
        var reference = plan.Picture is { } picture ? new ModelReferenceImage(picture, "image/png") : null;
        string? refusal = null;
        for (var attempt = 1; attempt <= DrawingAttempts; attempt++)
        {
            if (!await Move(ticket.JobId, LookJobSteps.Drawing, cancellationToken))
            {
                return (null, null, null);
            }

            var (drawn, failure) = await generation.Draw(
                ticket.BotId,
                prompt,
                ticket.UserId,
                plan.Job.ModelConnectionId,
                plan.Job.Model,
                reference,
                cancellationToken);
            if (drawn is null)
            {
                return (null, null, $"DroverHand could not make the look. {failure}");
            }

            if (!await Move(ticket.JobId, LookJobSteps.CuttingOut, cancellationToken))
            {
                return (null, null, null);
            }

            var read = PoseSheet.Read(drawn.Data, plan.Edge, key);
            if (read.Poses is { } poses)
            {
                return (poses, null, null);
            }

            refusal = read.Refusal;
            logger.LogInformation(
                "Pose sheet {Attempt} of look job {JobId} was not usable: {Refusal}",
                attempt,
                ticket.JobId,
                refusal);
        }

        return plan.Picture is { } fallback
            ? (PoseSheet.FromPicture(fallback, plan.Edge), LookWords.FellBack, null)
            : (null, null, LookWords.NoUsablePoses(refusal));
    }

    private static KeyColour KeyFor(Plan plan)
    {
        if (plan.Picture is { } picture)
        {
            using var bitmap = PoseSheet.Decode(picture);
            if (bitmap is not null)
            {
                return KeyColour.For(bitmap);
            }
        }

        return KeyColour.For(plan.Job.Description);
    }

    private async Task Keep(
        LookJobTicket ticket,
        LookPoses poses,
        int maxFrames,
        string? note,
        CancellationToken cancellationToken)
    {
        var spaceId = tenant.SpaceId ?? throw new InvalidOperationException("A look job needs a space.");
        if (LookAnimator.Compose(poses, maxFrames, MaxFileBytes) is not { } animation)
        {
            await Fail(ticket.JobId, "The animation sheet is too large for this server.", cancellationToken);
            return;
        }

        var sheet = await avatars.StoreSheet(
            ticket.BotId,
            animation.Sheet,
            animation.Width,
            animation.Height,
            spaceId,
            ticket.UserId,
            cancellationToken);
        if (sheet.File is not { } sheetFile)
        {
            await Fail(ticket.JobId, sheet.Detail ?? "DroverHand could not store the animation.", cancellationToken);
            return;
        }

        var still = await avatars.StorePicture(
            ticket.BotId,
            animation.Still,
            animation.Edge,
            spaceId,
            ticket.UserId,
            cancellationToken);
        if (still.File is not { } stillFile)
        {
            await avatars.RemoveUpload(ticket.BotId, sheetFile.Id, CancellationToken.None);
            await Fail(ticket.JobId, still.Detail ?? "DroverHand could not store the picture.", cancellationToken);
            return;
        }

        if (!await Finish(ticket.JobId, sheetFile.Id, stillFile.Id, animation.Description, note))
        {
            await avatars.RemoveUpload(ticket.BotId, sheetFile.Id, CancellationToken.None);
            await avatars.RemoveUpload(ticket.BotId, stillFile.Id, CancellationToken.None);
            return;
        }

        logger.LogInformation("Look job {JobId} for bot {BotId} is ready as sheet {SheetId}", ticket.JobId, ticket.BotId, sheetFile.Id);
    }

    // The files are stored by now, so the row is finished even when the server is stopping: a stored look that no
    // row names would be left behind.
    private async Task<bool> Finish(Guid jobId, Guid sheetFileId, Guid stillFileId, SpriteSheet sheet, string? note)
    {
        await using var work = await scope.Begin(CancellationToken.None);
        if (await jobs.GetForUpdate(jobId, CancellationToken.None) is not { Status: LookJobStatuses.Working } job)
        {
            return false;
        }

        job.Status = LookJobStatuses.Ready;
        job.SheetFileId = sheetFileId;
        job.StillFileId = stillFileId;
        job.Sheet = sheet;
        job.Note = note;
        job.UpdatedAt = time.GetUtcNow();
        await work.Commit(CancellationToken.None);
        return true;
    }

    /// <summary>Moves the job to its next step. False when the job was replaced or discarded, and the work stops.</summary>
    private async Task<bool> Move(Guid jobId, string step, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        if (await jobs.GetForUpdate(jobId, cancellationToken) is not { Status: LookJobStatuses.Working } job)
        {
            return false;
        }

        job.Step = step;
        job.UpdatedAt = time.GetUtcNow();
        await work.Commit(cancellationToken);
        return true;
    }

    #endregion

    #region Nested Types

    private sealed record Plan(LookJob Job, byte[]? Picture, int Edge, int MaxFrames);

    #endregion
}

/// <summary>The sentences a look job says to the person who asked for it.</summary>
internal static class LookWords
{
    #region Constants

    public const string FellBack =
        "The model did not draw usable poses, so this look moves the picture instead. Make it again for expressions.";

    public const string Lost = "The server stopped while this look was being made. Start it again.";

    #endregion

    #region Public Methods

    public static string OnlyMoves(string model) =>
        $"{model} cannot copy a picture, so this look moves the picture instead. For expressions, choose a model that keeps the picture, or make the look from a description.";

    public static string NoUsablePoses(string? refusal) =>
        $"{refusal ?? "The model did not draw usable poses."} Try again, or choose another image model.";

    #endregion
}
