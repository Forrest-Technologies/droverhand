namespace Drover.Server.Bots;

/// <summary>
/// The bot editor's API: a bot's whole definition, its tools, and its schedules. Every route here is for the
/// space's owners and admins only, and every change is checked and audited by the service it calls. Running a
/// schedule once starts a run and tells the workers after the commit, so that route sits outside the tenant scope
/// filter and the service opens its own scope.
/// </summary>
public static class BotEditorEndpoints
{
    #region Private Fields

    private const string UnknownGrant = "Set a tool to off, ask, or allow.";

    #endregion

    #region Public Methods

    public static RouteGroupBuilder MapBotEditorEndpoints(this RouteGroupBuilder bots)
    {
        var bot = bots.MapGroup("/{botId:guid}").RequireSpaceRole(MembershipRole.Admin);
        bot.MapGet("/definition", GetDefinition).WithName("GetBotDefinition");
        bot.MapPut("/definition", UpdateDefinition).WithName("UpdateBotDefinition");
        bot.MapPut("/parent", Move)
            .WithName("MoveBot")
            .WithSummary("Moves the bot, with everything beneath it, to beneath another bot, or to the top when the parent is null.");
        bot.MapPost("/duplicate", Duplicate).WithName("DuplicateBot");
        bot.MapPost("/pause", Pause).WithName("PauseBot");
        bot.MapPost("/resume", Resume).WithName("ResumeBot");
        bot.MapDelete("/", Remove).WithName("RemoveBot");
        bot.MapGet("/tools", ListTools).WithName("ListBotTools");
        bot.MapPut("/tools", SetGrants)
            .WithName("SetBotToolGrants")
            .WithSummary("Sets several tools at once. Every change is checked before any is made: all of them hold or none does.");
        bot.MapPut("/tools/{toolId:guid}", SetGrant).WithName("SetBotToolGrant");
        bot.MapGet("/schedules", ListSchedules).WithName("ListBotSchedules");
        bot.MapPost("/schedules", CreateSchedule).WithName("CreateBotSchedule");
        bot.MapPost("/schedules/check", CheckSchedule)
            .WithName("CheckBotSchedule")
            .WithSummary("Checks a time as saving a schedule would: the sentence it would be refused with, or its next times.");
        bot.MapGet("/schedules/options", GetRoutineOptions)
            .WithName("GetBotRoutineOptions")
            .WithSummary("Whether a routine may be started by a call on this server, and the limits on a call.");
        bot.MapPut("/schedules/{scheduleId:guid}", UpdateSchedule).WithName("UpdateBotSchedule");
        bot.MapPost("/schedules/{scheduleId:guid}/call-secret", ReplaceCallSecret)
            .WithName("ReplaceBotScheduleCallSecret")
            .WithSummary("Gives a call routine a new secret, which ends the old one at once. The answer holds the new secret; it is never given again.");
        bot.MapDelete("/schedules/{scheduleId:guid}", RemoveSchedule).WithName("RemoveBotSchedule");
        bot.MapGet("/rules", ListRules).WithName("ListBotRules");
        bot.MapPost("/rules", CreateRule).WithName("CreateBotRule");
        bot.MapPut("/rules/{ruleId:guid}", UpdateRule).WithName("UpdateBotRule");
        bot.MapDelete("/rules/{ruleId:guid}", RemoveRule).WithName("RemoveBotRule");
        bot.MapGet("/rules/options", GetRuleOptions).WithName("GetBotRuleOptions");
        bot.MapGet("/sandbox/options", GetSandboxOptions).WithName("GetBotSandboxOptions");
        bot.MapGet("/limits/options", GetRunLimitOptions).WithName("GetBotRunLimitOptions")
            .WithSummary("The space's limits on one run, which a bot's own limits may only lower.");
        return bots;
    }

    /// <summary>
    /// "Try it" and reading a sentence may wait on the space's decision model, so they sit outside the tenant scope
    /// filter: the service reads what it needs in its own short scope and asks the model with none open.
    /// </summary>
    public static RouteGroupBuilder MapRuleTrial(this RouteGroupBuilder space)
    {
        space.MapPost("/bots/{botId:guid}/rules/try", TryRules).RequireSpaceRole(MembershipRole.Admin).WithName("TryBotRules");
        space.MapPost("/bots/{botId:guid}/rules/read-sentence", ReadSentence).RequireSpaceRole(MembershipRole.Admin).WithName("ReadBotRuleSentence");
        return space;
    }

    public static RouteGroupBuilder MapScheduleRunOnce(this RouteGroupBuilder space)
    {
        space.MapPost("/bots/{botId:guid}/schedules/{scheduleId:guid}/run-once", RunScheduleOnce)
            .RequireSpaceRole(MembershipRole.Admin)
            .WithName("RunBotScheduleOnce")
            .WithSummary("Sends the schedule's prompt once now, as the caller's own message, and returns the conversation. The schedule's next time does not change.");
        return space;
    }

    #endregion

    #region Definition

    private static async Task<Results<Ok<BotDetail>, NotFound>> GetDefinition(Guid botId, HttpContext context, BotService bots) =>
        await bots.FindBotView(botId, context.RequestAborted) is { } view
            ? TypedResults.Ok(view.ToDetail())
            : TypedResults.NotFound();

    private static async Task<Results<Ok<BotDetail>, NotFound, ProblemHttpResult>> UpdateDefinition(
        Guid botId,
        UpdateBotRequest request,
        HttpContext context,
        BotService bots)
    {
        if (await bots.FindBotView(botId, context.RequestAborted) is not { } current)
        {
            return TypedResults.NotFound();
        }

        if (request.Avatar is { } avatar)
        {
            if (avatar.SheetFileId is { } sheetId && current.Bot.Avatar.SheetFileId != sheetId)
            {
                return BotLookEndpoints.AnimationRetired();
            }

            request = request with { Avatar = avatar with { SheetFileId = null, Sheet = null } };
        }

        var edit = request.ToEdit(current);
        var change = await bots.Update(
            botId, edit, AuditActor.Person(context.GetSpaceAccess().UserId), keepRetiredSheet: true, context.RequestAborted);
        return Answer(change);
    }

    private static async Task<Results<Ok<BotDetail>, NotFound, ProblemHttpResult>> Move(
        Guid botId,
        MoveBotRequest request,
        HttpContext context,
        BotService bots) =>
        Answer(await bots.Move(botId, request.ParentBotId, AuditActor.Person(context.GetSpaceAccess().UserId), context.RequestAborted));

    private static async Task<Results<Created<BotDetail>, NotFound, ProblemHttpResult>> Duplicate(Guid botId, HttpContext context, BotService bots)
    {
        var access = context.GetSpaceAccess();
        var change = await bots.Duplicate(botId, access.UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.View is { } copy
            ? TypedResults.Created($"/api/spaces/{access.SpaceId}/bots/{copy.Bot.Id}/definition", copy.ToDetail())
            : TypedResults.NotFound();
    }

    private static async Task<Results<Ok<BotDetail>, NotFound, ProblemHttpResult>> Pause(Guid botId, HttpContext context, BotService bots) =>
        Answer(await bots.Pause(botId, AuditActor.Person(context.GetSpaceAccess().UserId), context.RequestAborted));

    private static async Task<Results<Ok<BotDetail>, NotFound, ProblemHttpResult>> Resume(Guid botId, HttpContext context, BotService bots) =>
        Answer(await bots.Resume(botId, AuditActor.Person(context.GetSpaceAccess().UserId), context.RequestAborted));

    /// <summary>
    /// Removes the bot. <c>beneath</c> is "remove" or "keep", and is required when the bot has bots beneath it: without
    /// it the answer is 400 with a title saying a choice is needed, so no client can skip asking the person.
    /// </summary>
    private static async Task<Results<NoContent, NotFound, ProblemHttpResult>> Remove(
        Guid botId,
        string? beneath,
        HttpContext context,
        BotService bots)
    {
        var choice = Words.Read<BotsBeneath>(beneath);

        if (beneath is not null && choice is null)
        {
            return TypedResults.Problem(title: "Choose remove or keep for the bots beneath it.", statusCode: StatusCodes.Status400BadRequest);
        }

        var change = await bots.Remove(botId, choice, AuditActor.Person(context.GetSpaceAccess().UserId), context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.Bot is null ? TypedResults.NotFound() : TypedResults.NoContent();
    }

    #endregion

    #region Tools

    private static async Task<Results<Ok<List<BotToolEntry>>, NotFound>> ListTools(Guid botId, HttpContext context, GrantService grants) =>
        await grants.ListTools(botId, context.RequestAborted) is { } tools
            ? TypedResults.Ok(tools.Select(tool => tool.ToEntry()).ToList())
            : TypedResults.NotFound();

    private static async Task<Results<Ok<BotToolEntry>, NotFound, ProblemHttpResult>> SetGrant(
        Guid botId,
        Guid toolId,
        SetToolGrantRequest request,
        HttpContext context,
        GrantService grants)
    {
        if (!TryRead(request.Grant, out var effect))
        {
            return TypedResults.Problem(title: UnknownGrant, statusCode: StatusCodes.Status400BadRequest);
        }

        var change = await grants.SetGrant(botId, toolId, effect, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status409Conflict);
        }

        return change.Tool is { } tool ? TypedResults.Ok(tool.ToEntry()) : TypedResults.NotFound();
    }

    private static async Task<Results<Ok<List<BotToolEntry>>, NotFound, ProblemHttpResult>> SetGrants(
        Guid botId,
        SetToolGrantsRequest request,
        HttpContext context,
        GrantService grants)
    {
        List<WantedGrant> wanted = [];

        foreach (var asked in request.Grants ?? [])
        {
            if (!TryRead(asked.Grant, out var effect))
            {
                return TypedResults.Problem(title: UnknownGrant, statusCode: StatusCodes.Status400BadRequest);
            }

            wanted.Add(new(asked.ToolId, effect));
        }

        if (wanted.Count == 0 || wanted.DistinctBy(one => one.ToolId).Count() != wanted.Count)
        {
            return TypedResults.Problem(title: "Name each tool once, and at least one.", statusCode: StatusCodes.Status400BadRequest);
        }

        var change = await grants.SetGrants(botId, wanted, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status409Conflict);
        }

        return change.Tools is { } tools ? TypedResults.Ok(tools.Select(tool => tool.ToEntry()).ToList()) : TypedResults.NotFound();
    }

    // "off" is no grant. Anything other than the three words is not a grant at all.
    private static bool TryRead(string? grant, out GrantEffect? effect)
    {
        effect = grant switch
        {
            "allow" => GrantEffect.Allow,
            "ask" => GrantEffect.Ask,
            _ => null,
        };
        return effect is not null || grant is "off";
    }

    #endregion

    #region Schedules

    private static async Task<Results<Ok<List<BotScheduleResponse>>, NotFound>> ListSchedules(Guid botId, HttpContext context, ScheduleService schedules) =>
        await schedules.ListSchedules(botId, context.RequestAborted) is { } found
            ? TypedResults.Ok(found.Select(schedule => schedule.ToResponse()).ToList())
            : TypedResults.NotFound();

    private static async Task<Ok<ScheduleCheckResponse>> CheckSchedule(Guid botId, ScheduleCheckBody body, HttpContext context, ScheduleService schedules)
    {
        var check = await schedules.Check(botId, body.Cron ?? string.Empty, body.TimeZone ?? string.Empty, body.ScheduleId, body.Enabled ?? true, context.RequestAborted);
        return TypedResults.Ok(new ScheduleCheckResponse(check.Problem, check.Next));
    }

    private static async Task<Results<Created<BotScheduleResponse>, NotFound, ProblemHttpResult>> CreateSchedule(
        Guid botId,
        BotScheduleBody body,
        HttpContext context,
        ScheduleService schedules)
    {
        var access = context.GetSpaceAccess();
        var change = await schedules.Create(botId, body.ToEdit(), access.UserId, context.RequestAborted);
        NoStoreWhenSecret(context, change);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.Schedule is { } schedule
            ? TypedResults.Created($"/api/spaces/{access.SpaceId}/bots/{botId}/schedules/{schedule.Id}", change.ToResponse())
            : TypedResults.NotFound();
    }

    private static async Task<Results<Ok<BotScheduleResponse>, NotFound, ProblemHttpResult>> UpdateSchedule(
        Guid botId,
        Guid scheduleId,
        BotScheduleBody body,
        HttpContext context,
        ScheduleService schedules)
    {
        var change = await schedules.Update(botId, scheduleId, body.ToEdit(), context.GetSpaceAccess().UserId, context.RequestAborted);
        NoStoreWhenSecret(context, change);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.Schedule is null ? TypedResults.NotFound() : TypedResults.Ok(change.ToResponse());
    }

    private static async Task<Results<Ok<BotScheduleResponse>, NotFound, ProblemHttpResult>> ReplaceCallSecret(
        Guid botId,
        Guid scheduleId,
        HttpContext context,
        ScheduleService schedules)
    {
        var change = await schedules.ReplaceCallSecret(botId, scheduleId, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status409Conflict);
        }

        NoStoreWhenSecret(context, change);
        return change.Schedule is null ? TypedResults.NotFound() : TypedResults.Ok(change.ToResponse());
    }

    /// <summary>An answer that holds a call routine's secret is not kept by anything between here and the person.</summary>
    private static void NoStoreWhenSecret(HttpContext context, ScheduleChange change)
    {
        if (change.CallSecret is not null)
        {
            context.Response.Headers.CacheControl = "no-store";
        }
    }

    private static async Task<Ok<RoutineOptionsResponse>> GetRoutineOptions(HttpContext context, PolicyService policies)
    {
        var limits = await policies.GetCalls(context.GetSpaceAccess().SpaceId, context.RequestAborted);
        return TypedResults.Ok(new RoutineOptionsResponse(
            policies.Deployment.AllowCallRoutines,
            limits.MaxBodyBytes == int.MaxValue ? null : limits.MaxBodyBytes,
            limits.MaxPerRoutinePerHour == int.MaxValue ? null : limits.MaxPerRoutinePerHour));
    }

    private static async Task<Results<NoContent, NotFound>> RemoveSchedule(Guid botId, Guid scheduleId, HttpContext context, ScheduleService schedules) =>
        await schedules.Remove(botId, scheduleId, context.GetSpaceAccess().UserId, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.NotFound();

    private static async Task<Results<Accepted<ScheduleRunOnceResponse>, NotFound, ProblemHttpResult>> RunScheduleOnce(
        Guid botId,
        Guid scheduleId,
        HttpContext context,
        ScheduleFiring firing)
    {
        var access = context.GetSpaceAccess();
        var trial = await firing.RunOnce(botId, scheduleId, access.UserId, context.RequestAborted);

        return trial switch
        {
            { Problem: { } problem } => TypedResults.Problem(title: problem, statusCode: StatusCodes.Status409Conflict),
            { ThreadId: { } threadId } => TypedResults.Accepted(
                trial.RunId is { } runId ? $"/api/spaces/{access.SpaceId}/runs/{runId}" : null,
                new ScheduleRunOnceResponse(threadId, trial.RunId)),
            _ => TypedResults.NotFound(),
        };
    }

    #endregion

    #region Sandbox

    // What this server lets a sandbox be: what the deployment allows and the provider can do, the narrower of the two.
    // The same for every bot; it sits here so the editor asks with the access it already has.
    private static Ok<BotSandboxOptions> GetSandboxOptions(SandboxAvailability sandboxes, PolicyService policies)
    {
        var openAllowed = policies.Deployment.AllowOpenSandboxNetwork;
        List<string> networks =
        [
            .. Enum.GetValues<NetworkAccess>()
                .Where(access => sandboxes.OffersNetwork(access) && (access is not NetworkAccess.Open || openAllowed))
                .Select(Words.Of),
        ];

        return TypedResults.Ok(new BotSandboxOptions(
            sandboxes.IsConfigured,
            openAllowed && sandboxes.OffersNetwork(NetworkAccess.Open),
            policies.Deployment.MaxSandboxIdleMinutes,
            policies.Deployment.AllowDesktopSandboxes && sandboxes.OffersDesktop,
            networks,
            sandboxes.PauseKeepsProcesses));
    }

    #endregion

    #region Limits

    // What the bot's space lets one run use. The same for every bot of the space; it sits here so the editor asks with
    // the access it already has.
    private static async Task<Ok<BotRunLimitOptions>> GetRunLimitOptions(HttpContext context, PolicyService policies)
    {
        var limits = await policies.GetRuns(context.GetSpaceAccess().SpaceId, context.RequestAborted);
        return TypedResults.Ok(new BotRunLimitOptions(
            limits.MaxSteps == int.MaxValue ? null : limits.MaxSteps,
            limits.MaxTokens,
            limits.MaxDelegations,
            limits.CanRemoveUsageLimit));
    }

    #endregion

    #region Rules

    // What the server's deployment rules leave a rule to use, and whether a sentence can be read. The same for every
    // bot, so a missing bot is still an answer. It sits here so the editor asks with the access it already has.
    private static async Task<Ok<BotRuleOptions>> GetRuleOptions(HttpContext context, RuleService rules)
    {
        var access = context.GetSpaceAccess();
        var sentences = await rules.SentenceOffer(access.SpaceId, access.UserId, context.RequestAborted);
        return TypedResults.Ok(new BotRuleOptions(rules.AllowsWrittenPatterns) { SentenceRules = sentences });
    }

    // Any member reads a bot's rules, so a rule for all bots says only whether it is off for this bot (OffHere), never
    // which other bots it is off for. The full list is on the Rules screen's routes, which are for owners and admins.
    private static async Task<Results<Ok<List<BotRuleResponse>>, NotFound>> ListRules(Guid botId, HttpContext context, RuleService rules) =>
        await rules.ListRules(botId, context.RequestAborted) is { } found
            ? TypedResults.Ok((await rules.Describe(found, context.RequestAborted)).ConvertAll(rule => rule with { OffFor = [] }))
            : TypedResults.NotFound();

    private static async Task<Results<Created<BotRuleResponse>, NotFound, ProblemHttpResult>> CreateRule(
        Guid botId,
        BotRuleBody body,
        HttpContext context,
        RuleService rules)
    {
        var access = context.GetSpaceAccess();
        var change = await rules.Create(botId, body, access.UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.Rule is { } rule
            ? TypedResults.Created($"/api/spaces/{access.SpaceId}/bots/{botId}/rules/{rule.Rule.Id}", (await rules.Describe([rule], context.RequestAborted))[0])
            : TypedResults.NotFound();
    }

    private static async Task<Results<Ok<BotRuleResponse>, NotFound, ProblemHttpResult>> UpdateRule(
        Guid botId,
        Guid ruleId,
        BotRuleBody body,
        HttpContext context,
        RuleService rules)
    {
        var change = await rules.Update(botId, ruleId, body, context.GetSpaceAccess().UserId, context.RequestAborted);

        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.Rule is { } rule ? TypedResults.Ok((await rules.Describe([rule], context.RequestAborted))[0]) : TypedResults.NotFound();
    }

    private static async Task<Results<NoContent, NotFound>> RemoveRule(Guid botId, Guid ruleId, HttpContext context, RuleService rules) =>
        await rules.Remove(botId, ruleId, context.GetSpaceAccess().UserId, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.NotFound();

    /// <summary>What a run would do with a sample. It changes nothing, and it runs the evaluator a run uses.</summary>
    private static async Task<Results<Ok<TryRulesResponse>, NotFound, ProblemHttpResult>> TryRules(
        Guid botId,
        TryRulesRequest request,
        HttpContext context,
        RuleService rules)
    {
        var trial = await rules.Try(botId, request, context.RequestAborted);

        if (trial.BotMissing)
        {
            return TypedResults.NotFound();
        }

        if (trial.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        var outcome = trial.Outcome;
        return TypedResults.Ok(new TryRulesResponse(
            outcome is null ? null : Words.Of(outcome.Effect),
            outcome?.Rule.Id is { } id && id != Guid.Empty ? id : null,
            outcome?.Rule.Name,
            outcome?.Why,
            outcome?.RedactedText,
            outcome?.RedactedJson?.GetRawText(),
            [.. (outcome?.Applied ?? []).Select(rule => rule.Name)])
        {
            CatchesCommonForms = trial.TriedAPattern,
            Judgment = trial.Judged is { } judged ? Words.Of(judged.Judgment) : null,
            Probability = trial.Judged?.Probability,
        });
    }

    /// <summary>A draft read from one sentence. It stores nothing, and it asks the decision model with no tenant scope open.</summary>
    private static async Task<Results<Ok<SentenceReading>, NotFound, ProblemHttpResult>> ReadSentence(
        Guid botId,
        ReadSentenceRequest request,
        HttpContext context,
        RuleService rules)
    {
        var reading = await rules.ReadSentence(botId, request.Sentence, context.RequestAborted);

        if (reading.BotMissing)
        {
            return TypedResults.NotFound();
        }

        if (reading.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return TypedResults.Ok(new SentenceReading(reading.Draft!) { Note = reading.Note });
    }

    #endregion

    #region Private Methods

    private static Results<Ok<BotDetail>, NotFound, ProblemHttpResult> Answer(BotChange change)
    {
        if (change.Problem is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        return change.View is { } view ? TypedResults.Ok(view.ToDetail()) : TypedResults.NotFound();
    }

    #endregion
}
