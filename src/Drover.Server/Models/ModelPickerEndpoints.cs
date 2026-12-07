namespace Drover.Server.Models;

/// <summary>
/// What the model picker reads and writes outside a conversation: the space's whole model list, for the bot editor,
/// and the models a person starred. Both run under the tenant scope filter: neither waits on a provider.
/// </summary>
public static class ModelPickerEndpoints
{
    #region Public Methods

    public static RouteGroupBuilder MapModelPickerEndpoints(this RouteGroupBuilder space)
    {
        space.MapGet("/models", ListSpaceModels)
            .WithName("ListSpaceModels")
            .WithSummary("Every chat model the caller may use in the space, on every model connection, with the efforts and web search each takes and whether the caller starred it, and the connections they cannot use yet with why. No cost filter: this is the list the bot editor chooses from.");
        space.MapPut("/model-favorites", SetModelFavorite)
            .WithName("SetModelFavorite")
            .WithSummary("Stars or unstars a model for the caller in this space. Always the caller's own, and idempotent. A connection that is not in the space is not found.");
        return space;
    }

    #endregion

    #region Endpoints

    private static async Task<Ok<ModelChoices>> ListSpaceModels(HttpContext context, ConversationModels models) =>
        TypedResults.Ok(await models.ListSpaceModels(context.RequestAborted));

    private static async Task<Results<NoContent, NotFound, ProblemHttpResult>> SetModelFavorite(
        SetModelFavoriteRequest request,
        HttpContext context,
        ModelFavoriteService favorites)
    {
        var change = await favorites.SetFavorite(request.ConnectionId, request.Model, request.Favorite, context.RequestAborted);

        return change switch
        {
            { ConnectionFound: false } => TypedResults.NotFound(),
            { Problem: { } problem } => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.NoContent(),
        };
    }

    #endregion
}
