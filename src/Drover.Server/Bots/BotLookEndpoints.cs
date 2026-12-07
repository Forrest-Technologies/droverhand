namespace Drover.Server.Bots;

/// <summary>Manages a bot's still picture and retires the legacy animation routes.</summary>
public static class BotLookEndpoints
{
    #region Public Methods

    public static IEndpointRouteBuilder MapBotLookEndpoints(this RouteGroupBuilder space)
    {
        var rules = ((IEndpointRouteBuilder)space).ServiceProvider
            .GetRequiredService<IOptions<DeploymentPolicyOptions>>()
            .Value
            .Rules;
        var looks = space.MapGroup("/bots/{botId:guid}/look").RequireSpaceRole(MembershipRole.Admin);
        looks.MapPost("/picture", UploadPicture)
            .WithBodyLimit(rules.MaxFileBytes, declared => FileWords.TooLarge(declared, rules.MaxFileBytes))
            .WithName("UploadBotPicture");
        looks.MapPost("/sheet", AnimationRetired).WithName("UploadBotSheet");
        looks.MapDelete("/", RemovePicture).WithName("RemoveBotPicture");
        looks.MapDelete("/files/{fileId:guid}", RemoveUnkeptPicture).WithName("RemoveUnkeptBotPicture");
        looks.MapGet("/options", GetGenerationOptions).WithName("GetBotLookOptions");
        looks.MapPost("/generate", GenerateOptions).WithName("GenerateBotLookOptions");
        looks.MapPost("/animation", AnimationRetired).WithName("StartBotAnimation");
        looks.MapGet("/animation/job", AnimationRetired).WithName("GetBotAnimationJob");
        looks.MapPost("/animation/job/accept", AnimationRetired).WithName("AcceptBotAnimation");
        looks.MapDelete("/animation/job", DiscardAnimation).WithName("DiscardBotAnimation");
        looks.MapDelete("/animation", RemoveAnimation).WithName("RemoveBotAnimation");
        return space;
    }

    #endregion

    #region Endpoints

    internal static ProblemHttpResult AnimationRetired() => TypedResults.Problem(
        title: "Sprite animation has been retired. Live avatars are configured on the server.",
        statusCode: StatusCodes.Status410Gone);

    private static async Task<Results<Created<FileResponse>, NotFound, ProblemHttpResult>> UploadPicture(
        Guid botId,
        HttpContext context,
        BotAvatarService avatars)
    {
        var access = context.GetSpaceAccess();
        var upload = await avatars.Upload(
            botId,
            context.Request.Body,
            access.SpaceId,
            access.UserId,
            context.RequestAborted);
        return upload switch
        {
            { File: { } file } => TypedResults.Created(
                $"/api/spaces/{access.SpaceId}/files/{file.Id}",
                file.ToResponse()),
            { Problem: FileProblem.NotFound } => TypedResults.NotFound(),
            _ => UploadProblem(upload),
        };
    }

    private static async Task<Results<Created<FileResponse>, NotFound, ProblemHttpResult>> UploadSheet(
        Guid botId,
        HttpContext context,
        BotAvatarService avatars)
    {
        var access = context.GetSpaceAccess();
        var upload = await avatars.UploadSheet(
            botId,
            context.Request.Body,
            access.SpaceId,
            access.UserId,
            context.RequestAborted);
        return upload switch
        {
            { File: { } file } => TypedResults.Created(
                $"/api/spaces/{access.SpaceId}/files/{file.Id}",
                file.ToResponse()),
            { Problem: FileProblem.NotFound } => TypedResults.NotFound(),
            _ => UploadProblem(upload),
        };
    }

    private static async Task<Results<NoContent, NotFound>> RemovePicture(
        Guid botId,
        HttpContext context,
        BotAvatarService avatars) =>
        await avatars.Remove(botId, context.RequestAborted) ? TypedResults.NoContent() : TypedResults.NotFound();

    private static async Task<Results<NoContent, NotFound>> RemoveUnkeptPicture(
        Guid botId,
        Guid fileId,
        HttpContext context,
        BotAvatarService avatars) =>
        await avatars.RemoveUpload(botId, fileId, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.NotFound();

    private static async Task<Results<Ok<BotLookOffer>, NotFound>> GetGenerationOptions(
        Guid botId,
        HttpContext context,
        BotLookGenerationService generation) =>
        await generation.GetOffer(botId, context.RequestAborted) is { } offer
            ? TypedResults.Ok(offer)
            : TypedResults.NotFound();

    private static async Task<Results<Ok<GeneratedBotLookOptions>, NotFound, ProblemHttpResult>> GenerateOptions(
        Guid botId,
        GenerateBotLookRequest request,
        HttpContext context,
        BotLookGenerationService generation)
    {
        var result = await generation.Generate(botId, request, context.GetSpaceAccess().UserId, context.RequestAborted);
        if (result.Result is { } options)
        {
            return TypedResults.Ok(options);
        }

        return result.Problem is "Bot not found."
            ? TypedResults.NotFound()
            : TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status400BadRequest);
    }

    private static async Task<Results<Accepted<LookJobBody>, NotFound, ProblemHttpResult>> StartAnimation(
        Guid botId,
        StartLookJobRequest request,
        HttpContext context,
        LookJobService jobs)
    {
        var access = context.GetSpaceAccess();
        var result = await jobs.Start(botId, request, access.UserId, context.RequestAborted);
        return result.Job is { } job
            ? TypedResults.Accepted($"/api/spaces/{access.SpaceId}/bots/{botId}/look/animation/job", job)
            : result.Problem is "Bot not found."
                ? TypedResults.NotFound()
                : TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status400BadRequest);
    }

    private static async Task<Results<Ok<LookJobBody>, NoContent>> GetAnimationJob(
        Guid botId,
        HttpContext context,
        LookJobService jobs) =>
        await jobs.Find(botId, context.RequestAborted) is { } job
            ? TypedResults.Ok(job)
            : TypedResults.NoContent();

    private static async Task<Results<Ok<BotDetail>, NotFound, ProblemHttpResult>> AcceptAnimation(
        Guid botId,
        HttpContext context,
        LookJobService jobs)
    {
        var result = await jobs.Accept(botId, context.GetSpaceAccess().UserId, context.RequestAborted);
        if (result.Detail is { } detail)
        {
            return TypedResults.Ok(detail);
        }

        return result.Problem is "Bot not found."
            ? TypedResults.NotFound()
            : TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status400BadRequest);
    }

    private static async Task<Results<NoContent, NotFound>> DiscardAnimation(
        Guid botId,
        HttpContext context,
        LookJobService jobs) =>
        await jobs.Discard(botId, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.NotFound();

    private static async Task<Results<NoContent, NotFound>> RemoveAnimation(
        Guid botId,
        HttpContext context,
        BotAvatarService avatars) =>
        await avatars.RemoveAnimation(botId, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.NotFound();

    private static ProblemHttpResult UploadProblem(FileUpload upload) =>
        TypedResults.Problem(
            title: upload.Detail,
            statusCode: upload.Refusal switch
            {
                FileRefusals.TooLarge => StatusCodes.Status413PayloadTooLarge,
                FileRefusals.StorageUnavailable => StatusCodes.Status503ServiceUnavailable,
                _ => StatusCodes.Status422UnprocessableEntity,
            },
            extensions: new Dictionary<string, object?> { ["refusal"] = upload.Refusal });

    #endregion
}
