namespace Drover.Server.Sandboxes;

/// <summary>
/// A person's controls for a bot's own sandbox: its state, pause, resume, restart, rebuild, turn off, its screen, the mouse and
/// keyboard, and a terminal. For the space's owners and admins, the people who may change the bot. These wait on the
/// sandbox provider, so they sit outside the tenant scope filter: the service opens its own short transactions and
/// holds none across a provider call. Every state-changing call is a POST and carries the antiforgery token, the
/// screen included, because looking at a paused sandbox resumes it. No answer names the provider or carries its ids
/// or tokens.
/// </summary>
public static class SandboxEndpoints
{
    #region Constants

    /// <summary>The largest body: a command of at most 4000 characters, every one escaped, with room to spare.</summary>
    private const long MaxBodyBytes = 64 * 1024;

    #endregion

    #region Public Methods

    public static IEndpointRouteBuilder MapSandboxEndpoints(this RouteGroupBuilder space)
    {
        var sandbox = space.MapGroup("/bots/{botId:guid}/sandbox")
            .RequireSpaceRole(MembershipRole.Admin)
            .WithBodyLimit(MaxBodyBytes);
        sandbox.MapGet("/", GetStatus).WithName("GetBotSandbox");
        sandbox.MapPost("/pause", Pause).WithName("PauseBotSandbox");
        sandbox.MapPost("/resume", Resume).WithName("ResumeBotSandbox");
        sandbox.MapPost("/restart", Restart).WithName("RestartBotSandbox")
            .WithSummary("Stops everything running in the sandbox. Its files are kept.");
        sandbox.MapPost("/rebuild", Rebuild).WithName("RebuildBotSandbox")
            .WithSummary("Replaces the sandbox with a fresh one. Its files are gone.");
        sandbox.MapPost("/turn-off", TurnOff).WithName("TurnOffBotSandbox")
            .WithSummary("Destroys the sandbox now. Its files are gone; the next use makes a new one.");
        sandbox.MapPost("/screen", Screen).WithName("GetBotSandboxScreen")
            .WithSummary("The sandbox's screen as a PNG, never stored. Use wake=false to capture only a running sandbox.");
        sandbox.MapPost("/input", Input).WithName("SendBotSandboxInput");
        sandbox.MapPost("/commands", RunCommand).WithName("RunBotSandboxCommand");
        space.MapPost(
                "/bots/{botId:guid}/sandbox/secret-input/card",
                GetSecretInputCard)
            .WithName("GetBotSandboxSecretInput");
        space.MapPost("/bots/{botId:guid}/sandbox/secret-input", SendSecretInput)
            .WithBodyLimit(MaxBodyBytes)
            .WithName("SendBotSandboxSecretInput");
        return space;
    }

    #endregion

    #region Endpoints

    private static async Task<Results<Ok<BotSandboxStatus>, NotFound, ProblemHttpResult>> GetStatus(
        Guid botId,
        HttpContext context,
        SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        return Answer(await sandboxes.GetStatus(access.SpaceId, access.UserId, botId, context.RequestAborted), TypedResults.Ok);
    }

    private static async Task<Results<Ok<BotSandboxStatus>, NotFound, ProblemHttpResult>> Pause(Guid botId, HttpContext context, SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        return Answer(await sandboxes.Pause(access.SpaceId, access.UserId, botId, context.RequestAborted), TypedResults.Ok);
    }

    private static async Task<Results<Ok<BotSandboxStatus>, NotFound, ProblemHttpResult>> Resume(Guid botId, HttpContext context, SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        return Answer(await sandboxes.Resume(access.SpaceId, access.UserId, botId, context.RequestAborted), TypedResults.Ok);
    }

    private static async Task<Results<Ok<BotSandboxStatus>, NotFound, ProblemHttpResult>> Restart(Guid botId, HttpContext context, SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        return Answer(await sandboxes.Restart(access.SpaceId, access.UserId, botId, context.RequestAborted), TypedResults.Ok);
    }

    private static async Task<Results<Ok<BotSandboxStatus>, NotFound, ProblemHttpResult>> Rebuild(Guid botId, HttpContext context, SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        return Answer(await sandboxes.Rebuild(access.SpaceId, access.UserId, botId, context.RequestAborted), TypedResults.Ok);
    }

    private static async Task<Results<Ok<BotSandboxStatus>, NotFound, ProblemHttpResult>> TurnOff(Guid botId, HttpContext context, SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        return Answer(await sandboxes.TurnOff(access.SpaceId, access.UserId, botId, context.RequestAborted), TypedResults.Ok);
    }

    private static async Task<Results<FileContentHttpResult, NotFound, ProblemHttpResult>> Screen(Guid botId, bool? wake, HttpContext context, SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        var shot = await sandboxes.Screen(access.SpaceId, access.UserId, botId, wake ?? true, context.RequestAborted);

        // A picture of somebody's screen: no cache anywhere keeps it.
        context.Response.Headers.CacheControl = "no-store";
        return Answer(shot, picture => TypedResults.File(picture.Png, "image/png"));
    }

    private static async Task<Results<NoContent, NotFound, ProblemHttpResult>> Input(
        Guid botId,
        SandboxInputRequest input,
        HttpContext context,
        SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        var sessionId = context.User.GetSessionId();
        var result = await sandboxes.Input(
            access.SpaceId,
            access.UserId,
            botId,
            input,
            context.RequestAborted,
            sessionId);
        return Answer(result, _ => TypedResults.NoContent());
    }

    private static async Task<Results<Ok<SandboxCommandResponse>, NotFound, ProblemHttpResult>> RunCommand(
        Guid botId,
        SandboxCommandRequest request,
        HttpContext context,
        SandboxControlService sandboxes)
    {
        var access = context.GetSpaceAccess();
        return Answer(await sandboxes.Run(access.SpaceId, access.UserId, botId, request.Command ?? string.Empty, context.RequestAborted), TypedResults.Ok);
    }

    private static async Task<Results<Ok<SecretInputCard>, NotFound, ProblemHttpResult>> GetSecretInputCard(
        Guid botId,
        SecretInputCardRequest request,
        HttpContext context,
        SecretInputService secrets)
    {
        var access = context.GetSpaceAccess();
        return Answer(
            await secrets.Card(access.SpaceId, access.UserId, botId, request.ToolCallId, context.RequestAborted),
            TypedResults.Ok);
    }

    private static async Task<Results<NoContent, NotFound, ProblemHttpResult>> SendSecretInput(
        Guid botId,
        JsonElement body,
        HttpContext context,
        SecretInputService secrets)
    {
        if (!TryReadSecretInput(body, out var request, out var problem))
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        var access = context.GetSpaceAccess();
        return Answer(
            await secrets.Submit(access.SpaceId, access.UserId, botId, request, context.RequestAborted),
            _ => TypedResults.NoContent());
    }

    #endregion

    #region Private Methods

    private static Results<TOk, NotFound, ProblemHttpResult> Answer<T, TOk>(SandboxControlResult<T> result, Func<T, TOk> ok)
        where TOk : IResult =>
        result.Refusal switch
        {
            SandboxControlRefusal.None => ok(result.Value!),
            SandboxControlRefusal.NotFound => TypedResults.NotFound(),
            SandboxControlRefusal.NotPermitted => TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status403Forbidden),
            SandboxControlRefusal.Invalid => TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status400BadRequest),
            _ => TypedResults.Problem(title: result.Problem, statusCode: StatusCodes.Status409Conflict),
        };

    private static bool TryReadSecretInput(JsonElement body, out SecretInputRequest request, out string problem)
    {
        request = null!;
        problem = string.Empty;
        if (body.ValueKind is not JsonValueKind.Object)
        {
            problem = "The field body must be an object.";
            return false;
        }

        if (!body.TryGetProperty("toolCallId", out var toolCall)
            || toolCall.ValueKind is not JsonValueKind.String
            || !toolCall.TryGetGuid(out var toolCallId))
        {
            problem = "The field toolCallId must be a call id.";
            return false;
        }

        if (!body.TryGetProperty("value", out var value) || value.ValueKind is not JsonValueKind.String)
        {
            problem = "The field value is required and must be text.";
            return false;
        }

        if (!body.TryGetProperty("x", out var xValue)
            || xValue.ValueKind is not JsonValueKind.Number
            || !xValue.TryGetInt32(out var x))
        {
            problem = "The field x must be a whole number.";
            return false;
        }

        if (!body.TryGetProperty("y", out var yValue)
            || yValue.ValueKind is not JsonValueKind.Number
            || !yValue.TryGetInt32(out var y))
        {
            problem = "The field y must be a whole number.";
            return false;
        }

        request = new SecretInputRequest(toolCallId, value.GetString() ?? string.Empty, x, y);
        return true;
    }

    #endregion
}
