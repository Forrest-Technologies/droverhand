namespace Drover.Server.Spaces;

/// <summary>
/// A space's bot defaults, under the space: every member reads them, owners and admins change them and apply one to
/// every bot. The service checks each default against the deployment; the role is checked here, never by a client.
/// </summary>
public static class BotDefaultsEndpoints
{
    #region Public Methods

    public static RouteGroupBuilder MapBotDefaultsEndpoints(this RouteGroupBuilder space)
    {
        space.MapGet("/bot-defaults", GetDefaults)
            .WithName("GetBotDefaults")
            .WithSummary("Gets what a new bot of the space starts with, and which defaults a bot may loosen.");
        space.MapPut("/bot-defaults", SetDefaults)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("SetBotDefaults")
            .WithSummary("Sets what a new bot of the space starts with. Bots above a locked default are brought down to it.");
        space.MapPost("/bot-defaults/preview", PreviewSave)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("PreviewBotDefaultsSave")
            .WithSummary("Lists every bot saving these defaults would bring down to a locked default, with what it would become.");
        space.MapGet("/bot-defaults/apply/{setting}", PreviewApply)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("PreviewBotDefaults")
            .WithSummary("Lists every bot whose setting differs from the space's default, with what it would become.");
        space.MapPost("/bot-defaults/apply", Apply)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("ApplyBotDefaults")
            .WithSummary("Sets one setting to the space's default on exactly the bots the preview listed.");
        return space;
    }

    #endregion

    #region Endpoints

    private static async Task<Results<Ok<SpaceBotDefaultsResponse>, NotFound>> GetDefaults(
        Guid spaceId,
        HttpContext context,
        BotDefaultsService defaults) =>
        await defaults.Get(spaceId, context.RequestAborted) is { } found
            ? TypedResults.Ok(found)
            : TypedResults.NotFound();

    private static async Task<Results<Ok<SpaceBotDefaultsResponse>, Conflict<BotDefaultsPreview>, NotFound, ProblemHttpResult>> SetDefaults(
        Guid spaceId,
        SetBotDefaultsRequest request,
        HttpContext context,
        BotDefaultsService defaults)
    {
        var save = await defaults.Set(
            spaceId, request.Defaults, request.Fingerprint, AuditActor.Person(context.GetSpaceAccess().UserId), context.RequestAborted);

        return save switch
        {
            { Defaults: { } saved } => TypedResults.Ok(saved),
            { Stale: { } now } => TypedResults.Conflict(now),
            { Problem: { } problem } => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.NotFound(),
        };
    }

    private static async Task<Results<Ok<BotDefaultsPreview>, NotFound, ProblemHttpResult>> PreviewSave(
        Guid spaceId,
        BotDefaultsBody request,
        HttpContext context,
        BotDefaultsService defaults) =>
        await defaults.PreviewSave(spaceId, request, context.RequestAborted) switch
        {
            ({ } preview, _) => TypedResults.Ok(preview),
            (_, { } problem) => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.NotFound(),
        };

    private static async Task<Results<Ok<BotDefaultsPreview>, NotFound>> PreviewApply(
        Guid spaceId,
        string setting,
        HttpContext context,
        BotDefaultsService defaults) =>
        await defaults.Preview(spaceId, setting, context.RequestAborted) is { } preview
            ? TypedResults.Ok(preview)
            : TypedResults.NotFound();

    // A list that no longer matches is a conflict carrying the list as it is now, so the person sees it before anything changes.
    private static async Task<Results<Ok<IReadOnlyList<BotDefaultsChange>>, Conflict<BotDefaultsPreview>, NotFound, ProblemHttpResult>> Apply(
        Guid spaceId,
        ApplyBotDefaultsRequest request,
        HttpContext context,
        BotDefaultsService defaults)
    {
        var applied = await defaults.Apply(spaceId, request, AuditActor.Person(context.GetSpaceAccess().UserId), context.RequestAborted);

        return applied switch
        {
            { Changed: { } changed } => TypedResults.Ok(changed),
            { Stale: { } now } => TypedResults.Conflict(now),
            { Problem: { } problem } => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.NotFound(),
        };
    }

    #endregion
}
