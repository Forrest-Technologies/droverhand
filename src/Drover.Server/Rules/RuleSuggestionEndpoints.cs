namespace Drover.Server.Rules;

/// <summary>
/// Answering a suggested rule. Any member of the space may reach the route, but an answer is only ever applied
/// for the person the suggestion was made for; anyone else gets what a suggestion they do not own looks like, a 404.
/// The route sits outside the tenant filter because the service opens the scope it works in, like posting a message.
/// </summary>
public static class RuleSuggestionEndpoints
{
    #region Public Methods

    public static RouteGroupBuilder MapRuleSuggestionEndpoints(this RouteGroupBuilder space)
    {
        space.MapPost("/rule-suggestions/{suggestionId:guid}/answer", Answer)
            .WithName("AnswerRuleSuggestion")
            .WithSummary("Answers a suggested rule for the person it was made for: yes adds it to the bot as a rule, or for all bots with all_bots, no turns it down. The same yes returns the rule it made.");
        return space;
    }

    #endregion

    #region Private Methods

    private static async Task<Results<Ok<RuleSuggestionResponse>, NotFound, ProblemHttpResult>> Answer(
        Guid suggestionId,
        AnswerRuleSuggestionRequest request,
        HttpContext context,
        RuleSuggestions suggestions)
    {
        var access = context.GetSpaceAccess();
        var word = request.Answer?.Trim().ToLowerInvariant();

        if (word is not ("yes" or "no"))
        {
            return TypedResults.Problem(title: "Answer \"yes\" or \"no\".", statusCode: StatusCodes.Status400BadRequest);
        }

        var result = await suggestions.Answer(access.SpaceId, access.UserId, access.Role, suggestionId, word is "yes", request.AllBots, context.RequestAborted);
        return result.Kind switch
        {
            SuggestionAnswerKind.Answered => TypedResults.Ok(result.Suggestion!),
            SuggestionAnswerKind.NotFound => TypedResults.NotFound(),
            _ => TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status409Conflict),
        };
    }

    #endregion
}
