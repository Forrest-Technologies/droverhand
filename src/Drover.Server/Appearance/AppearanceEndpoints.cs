namespace Drover.Server.Appearance;

/// <summary>Account routes for the theme choice that follows a signed-in person across devices.</summary>
public static class AppearanceEndpoints
{
    #region Public Methods

    public static IEndpointRouteBuilder MapAppearanceEndpoints(this RouteGroupBuilder api)
    {
        var appearance = api.MapGroup("/account/appearance").RequireAuthorization();
        appearance.MapGet("/", Get).WithName("GetAppearance")
            .WithSummary("Gets the signed-in person's account-wide appearance choice, or 404 when none is saved.");
        appearance.MapPut("/", Set)
            .WithBodyLimit(RequestLimits.Account)
            .WithName("SetAppearance")
            .WithSummary("Saves the signed-in person's appearance choice across devices.");
        return api;
    }

    #endregion

    #region Endpoints

    private static async Task<Results<Ok<AppearanceSetting>, NotFound>> Get(
        HttpContext context,
        AppearanceService appearance) =>
        await appearance.Get(context.User.GetUserId(), context.RequestAborted) is { } kept
            ? TypedResults.Ok(kept)
            : TypedResults.NotFound();

    private static async Task<Results<NoContent, ValidationProblem>> Set(
        AppearanceUpdate update,
        HttpContext context,
        AppearanceService appearance)
    {
        var setting = new AppearanceSetting(update.ThemeId, update.Mode, update.Accent, update.Liveness);
        return await appearance.Set(context.User.GetUserId(), setting, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.ValidationProblem(AppearanceService.ValidationErrors(setting));
    }

    #endregion
}
