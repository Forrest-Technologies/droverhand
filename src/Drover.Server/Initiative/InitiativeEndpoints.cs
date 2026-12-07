namespace Drover.Server.Initiative;

/// <summary>A person's initiative settings and game plan for one bot.</summary>
public static class InitiativeEndpoints
{
    #region Public Methods

    public static RouteGroupBuilder MapInitiativeEndpoints(this RouteGroupBuilder bots)
    {
        bots.MapGet("/{botId:guid}/initiative", GetInitiative).WithName("GetBotInitiative");
        bots.MapPut("/{botId:guid}/initiative", SetInitiative).WithName("SetBotInitiative");
        bots.MapPut("/{botId:guid}/initiative/pause", PauseInitiative).WithName("PauseBotInitiative");
        bots.MapGet("/{botId:guid}/plan", GetPlan).WithName("GetBotPlan");
        bots.MapPost("/{botId:guid}/plan", AddPlanEntry).WithName("AddBotPlanEntry");
        bots.MapPut("/{botId:guid}/plan/{entryId:guid}", ChangePlanEntry).WithName("ChangeBotPlanEntry");
        bots.MapDelete("/{botId:guid}/plan/{entryId:guid}", RemovePlanEntry).WithName("RemoveBotPlanEntry");
        return bots;
    }

    #endregion

    #region Settings

    private static async Task<Results<Ok<BotInitiativeResponse>, NotFound>> GetInitiative(
        Guid botId,
        string? zone,
        HttpContext context,
        InitiativeService initiatives) =>
        await initiatives.Get(
            botId,
            context.GetSpaceAccess().UserId,
            zone ?? "UTC",
            context.RequestAborted) is { } found
            ? TypedResults.Ok(ToResponse(found))
            : TypedResults.NotFound();

    private static async Task<Results<Ok<BotInitiativeResponse>, NotFound, ProblemHttpResult>> SetInitiative(
        Guid botId,
        UpdateInitiativeRequest request,
        HttpContext context,
        InitiativeService initiatives)
    {
        if (Read(request) is not { } edit)
        {
            return TypedResults.Problem(
                title: "Choose valid initiative settings.",
                statusCode: StatusCodes.Status400BadRequest);
        }

        try
        {
            var found = await initiatives.Set(botId, context.GetSpaceAccess().UserId, edit, context.RequestAborted);
            return found is null ? TypedResults.NotFound() : TypedResults.Ok(ToResponse(found));
        }
        catch (InitiativeException exception)
        {
            return TypedResults.Problem(title: exception.Message, statusCode: StatusCodes.Status400BadRequest);
        }
    }

    private static async Task<Results<Ok<BotInitiativeResponse>, NotFound>> PauseInitiative(
        Guid botId,
        PauseInitiativeRequest request,
        HttpContext context,
        InitiativeService initiatives) =>
        await initiatives.Pause(
            botId,
            context.GetSpaceAccess().UserId,
            request.Paused,
            request.TimeZone ?? "UTC",
            context.RequestAborted) is { } found
            ? TypedResults.Ok(ToResponse(found))
            : TypedResults.NotFound();

    #endregion

    #region Plan

    private static async Task<Results<Ok<IReadOnlyList<PlanEntryBody>>, NotFound>> GetPlan(
        Guid botId,
        HttpContext context,
        PlanService plans)
    {
        var plan = await plans.ListForPerson(botId, context.GetSpaceAccess().UserId, context.RequestAborted);
        return plan is null ? TypedResults.NotFound() : TypedResults.Ok(Entries(plan));
    }

    private static async Task<Results<Created<PlanEntryBody>, NotFound, ProblemHttpResult>> AddPlanEntry(
        Guid botId,
        AddPlanEntryRequest request,
        HttpContext context,
        PlanService plans)
    {
        if (Words.Read<PlanList>(request.List) is not { } list)
        {
            return TypedResults.Problem(
                title: "Choose goals, upcoming, loops, or ideas.",
                statusCode: StatusCodes.Status400BadRequest);
        }

        try
        {
            var entry = await plans.AddByPerson(
                botId,
                context.GetSpaceAccess().UserId,
                list,
                request.Text,
                request.Due,
                context.RequestAborted);
            return entry is null
                ? TypedResults.NotFound()
                : TypedResults.Created($"{context.Request.Path}/{entry.Id}", ToBody(entry, list));
        }
        catch (InitiativeException exception)
        {
            return TypedResults.Problem(title: exception.Message, statusCode: StatusCodes.Status400BadRequest);
        }
    }

    private static async Task<Results<Ok<PlanEntryBody>, NotFound, ProblemHttpResult>> ChangePlanEntry(
        Guid botId,
        Guid entryId,
        ChangePlanEntryRequest request,
        HttpContext context,
        PlanService plans)
    {
        if (Words.Read<PlanList>(request.List) is not { } list)
        {
            return TypedResults.Problem(
                title: "Choose goals, upcoming, loops, or ideas.",
                statusCode: StatusCodes.Status400BadRequest);
        }

        try
        {
            var entry = await plans.ChangeByPerson(
                botId,
                context.GetSpaceAccess().UserId,
                entryId,
                list,
                request.Text,
                request.Due,
                request.ClearDue,
                context.RequestAborted);
            return entry is null ? TypedResults.NotFound() : TypedResults.Ok(ToBody(entry, list));
        }
        catch (InitiativeException exception)
        {
            return TypedResults.Problem(title: exception.Message, statusCode: StatusCodes.Status400BadRequest);
        }
    }

    private static async Task<Results<NoContent, NotFound>> RemovePlanEntry(
        Guid botId,
        Guid entryId,
        HttpContext context,
        PlanService plans)
    {
        var entry = await plans.RemoveByPerson(botId, context.GetSpaceAccess().UserId, entryId, context.RequestAborted);
        return entry is null ? TypedResults.NotFound() : TypedResults.NoContent();
    }

    #endregion

    #region Reading

    private static InitiativeEdit? Read(UpdateInitiativeRequest request)
    {
        if (request.QuietHours is not { } quiet
            || request.Sources is not { } sources
            || request.DailyBudget is not { } budget
            || request.Kinds is not { } kinds
            || Words.Read<InitiativeLevel>(request.Level) is not { } level
            || Words.Read<UntrustedAction>(request.ActAfterUntrusted) is not { } act
            || Words.Read<DreamApply>(request.DreamApply) is not { } dream
            || !TimeOnly.TryParse(
                quiet.Start,
                CultureInfo.InvariantCulture,
                DateTimeStyles.None,
                out var start)
            || !TimeOnly.TryParse(
                quiet.End,
                CultureInfo.InvariantCulture,
                DateTimeStyles.None,
                out var end)
            || !TimeOnly.TryParse(request.BriefTime, CultureInfo.InvariantCulture, DateTimeStyles.None, out var brief))
        {
            return null;
        }

        List<InitiativeSource> readSources = [];
        foreach (var source in sources)
        {
            if (Words.Read<InitiativeSource>(source) is not { } read)
            {
                return null;
            }

            readSources.Add(read);
        }

        return new(
            level,
            readSources,
            new(start, end, quiet.TimeZone ?? "UTC"),
            brief,
            new(budget.Cost, budget.Tokens),
            act,
            request.MutedTopics ?? [],
            new(kinds.MorningBrief, kinds.HeadsUp, kinds.ReadyDraft),
            dream,
            request.ChangeFeeds);
    }

    private static BotInitiativeResponse ToResponse(PersonInitiative found)
    {
        var setting = found.Settings;
        var spend = found.Spend;
        return new(
            found.Bot.InitiativeAllowed,
            found.DeploymentAllowed,
            Words.Of(setting.Level),
            [.. setting.Sources.Select(Words.Of)],
            new(
                setting.QuietHours.Start.ToString("HH:mm", CultureInfo.InvariantCulture),
                setting.QuietHours.End.ToString("HH:mm", CultureInfo.InvariantCulture),
                setting.QuietHours.TimeZone),
            setting.BriefTime.ToString("HH:mm", CultureInfo.InvariantCulture),
            new(setting.DailyBudget.Cost, setting.DailyBudget.Tokens),
            InitiativeService.Spent(setting.DailyBudget, spend),
            new(spend.Cost, spend.Currency, spend.InputTokens, spend.OutputTokens, spend.HasUnpricedCalls),
            Words.Of(setting.ActAfterUntrusted),
            setting.MutedTopics,
            new(setting.Kinds.MorningBrief, setting.Kinds.HeadsUp, setting.Kinds.ReadyDraft),
            Words.Of(setting.DreamApply),
            Entries(found.Plan),
            setting.NextCheckAt,
            setting.NextBriefAt,
            setting.PausedUntil,
            setting.LastPassAt,
            [.. found.Feeds.Select(feed => new FeedChoiceBody(feed.ToolId, feed.Name, feed.Connection, feed.Selected))],
            setting.LastBriefAt,
            setting.LastBriefSent);
    }

    private static IReadOnlyList<PlanEntryBody> Entries(PlanContent plan) =>
    [
        .. ReadEntries(plan.Goals, PlanList.Goals),
        .. ReadEntries(plan.Upcoming, PlanList.Upcoming),
        .. ReadEntries(plan.Loops, PlanList.Loops),
        .. ReadEntries(plan.Ideas, PlanList.Ideas),
    ];

    private static IEnumerable<PlanEntryBody> ReadEntries(IEnumerable<PlanEntry> entries, PlanList list) =>
        entries.Select(entry => ToBody(entry, list));

    private static PlanEntryBody ToBody(PlanEntry entry, PlanList list) =>
        new(entry.Id, Words.Of(list), entry.Text, entry.Due, entry.Source, entry.SourceRef, entry.UpdatedAt);

    #endregion
}
