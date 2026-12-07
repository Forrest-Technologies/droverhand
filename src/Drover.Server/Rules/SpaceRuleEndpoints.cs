namespace Drover.Server.Rules;

/// <summary>
/// Rules for every bot in a space, written on the Rules screen, and switching one off for a single bot where it is not
/// locked. Every route is for the space's owners and admins, runs in the tenant scope, and every change is checked
/// and audited by the rule service.
/// </summary>
public static class SpaceRuleEndpoints
{
    #region Public Methods

    public static RouteGroupBuilder MapSpaceRuleEndpoints(this RouteGroupBuilder space)
    {
        var rules = space.MapGroup("/rules").RequireSpaceRole(MembershipRole.Admin);
        rules.MapGet("/", ListRules).WithName("ListSpaceRules");
        rules.MapGet("/options", GetOptions)
            .WithName("GetSpaceRuleOptions")
            .WithSummary("What a rule for all bots may use on this server. A rule for all bots is not written as a sentence yet.");
        rules.MapPost("/", CreateRule)
            .WithName("CreateSpaceRule")
            .WithSummary("Adds a rule every bot in the space follows, checked before any bot's own rules.");
        rules.MapPut("/{ruleId:guid}", UpdateRule)
            .WithName("UpdateSpaceRule")
            .WithSummary("Changes a rule for all bots. Locking it switches it back on for every bot it was off for.");
        rules.MapDelete("/{ruleId:guid}", RemoveRule).WithName("RemoveSpaceRule");
        space.MapPut("/bots/{botId:guid}/space-rules/{ruleId:guid}", SetForBot)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("SetSpaceRuleForBot")
            .WithSummary("Switches a rule for all bots on or off for one bot. A locked rule cannot be switched off.");
        return space;
    }

    #endregion

    #region Private Methods

    // A rule for all bots is written with conditions only for now: reading a sentence names one bot's tools.
    private static Ok<BotRuleOptions> GetOptions(RuleService rules) =>
        TypedResults.Ok(new BotRuleOptions(rules.AllowsWrittenPatterns));

    private static async Task<Ok<List<BotRuleResponse>>> ListRules(HttpContext context, RuleService rules) =>
        TypedResults.Ok(await rules.Describe(await rules.ListSpaceRules(context.RequestAborted), context.RequestAborted));

    private static async Task<Results<Created<BotRuleResponse>, ProblemHttpResult>> CreateRule(
        BotRuleBody body,
        HttpContext context,
        RuleService rules)
    {
        var access = context.GetSpaceAccess();
        var change = await rules.CreateSpaceRule(body, access.UserId, null, context.RequestAborted);

        return change.Rule is { } rule
            ? TypedResults.Created($"/api/spaces/{access.SpaceId}/rules/{rule.Rule.Id}", (await rules.Describe([rule], context.RequestAborted))[0])
            : TypedResults.Problem(title: change.Problem, statusCode: StatusCodes.Status400BadRequest);
    }

    private static async Task<Results<Ok<BotRuleResponse>, NotFound, ProblemHttpResult>> UpdateRule(
        Guid ruleId,
        BotRuleBody body,
        HttpContext context,
        RuleService rules) =>
        await Answer(await rules.UpdateSpaceRule(ruleId, body, context.GetSpaceAccess().UserId, context.RequestAborted), rules, context);

    private static async Task<Results<NoContent, NotFound>> RemoveRule(Guid ruleId, HttpContext context, RuleService rules) =>
        await rules.RemoveSpaceRule(ruleId, context.GetSpaceAccess().UserId, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.NotFound();

    private static async Task<Results<Ok<BotRuleResponse>, NotFound, ProblemHttpResult>> SetForBot(
        Guid botId,
        Guid ruleId,
        SpaceRuleForBotRequest request,
        HttpContext context,
        RuleService rules) =>
        await Answer(await rules.SetSpaceRuleForBot(botId, ruleId, request.On, context.GetSpaceAccess().UserId, context.RequestAborted), rules, context);

    private static async Task<Results<Ok<BotRuleResponse>, NotFound, ProblemHttpResult>> Answer(RuleChange change, RuleService rules, HttpContext context)
    {
        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.Rule is { } rule
            ? TypedResults.Ok((await rules.Describe([rule], context.RequestAborted))[0])
            : TypedResults.NotFound();
    }

    #endregion
}
