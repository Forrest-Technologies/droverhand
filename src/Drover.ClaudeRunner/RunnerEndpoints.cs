namespace Drover.ClaudeRunner;

/// <summary>
/// The runner's HTTP surface. Every route but the health check needs the shared secret. A profile is named only by
/// its id, which <see cref="Profiles"/> checks before anything touches the disk. No answer carries a code, a token or
/// anything the tool keeps in a profile.
/// </summary>
public static class RunnerEndpoints
{
    #region Public Methods

    /// <summary>Refuses every request but the health check that does not carry the shared secret as a bearer credential.</summary>
    public static Func<HttpContext, RequestDelegate, Task> RequireSecret(string secret)
    {
        var expected = SHA256.HashData(Encoding.UTF8.GetBytes(secret));

        return async (context, next) =>
        {
            if (context.Request.Path.Equals("/health", StringComparison.Ordinal))
            {
                await next(context);
                return;
            }

            var header = context.Request.Headers.Authorization.ToString();
            var given = header.StartsWith("Bearer ", StringComparison.Ordinal) ? header["Bearer ".Length..] : string.Empty;

            if (!CryptographicOperations.FixedTimeEquals(SHA256.HashData(Encoding.UTF8.GetBytes(given)), expected))
            {
                context.Response.StatusCode = StatusCodes.Status401Unauthorized;
                return;
            }

            await next(context);
        };
    }

    public static void MapRunnerEndpoints(this IEndpointRouteBuilder app)
    {
        app.MapGet("/health", (Installer installer) => Results.Ok(new { installed = installer.IsInstalled, installing = installer.IsInstalling }));
        app.MapPost("/v1/sign-ins", StartSignIn);
        app.MapPost("/v1/sign-ins/{profile}/code", FinishSignIn);
        app.MapGet("/v1/profiles/{profile}", ReadProfile);
        app.MapGet("/v1/profiles/{profile}/models", ReadModels);
        app.MapDelete("/v1/profiles/{profile}", DeleteProfile);
        app.MapPost("/v1/profiles/{profile}/turns", RunTurn);
    }

    #endregion

    #region Private Methods

    private static async Task<IResult> StartSignIn(SignIns signIns, HttpContext context) =>
        await signIns.Start(context.RequestAborted) switch
        {
            SignInStart.Begun begun => Results.Ok(new { profile = begun.Profile, address = begun.Address.AbsoluteUri }),
            SignInStart.Installing => Unavailable("installing", "The command line tool is being installed. Try again in a minute or two."),
            SignInStart.InstallFailed => Unavailable("install_failed", "The command line tool could not be installed. The runner's log shows the installer's last output."),
            SignInStart.Busy => Unavailable("busy", "Too many sign-ins are waiting. Try again in a few minutes."),
            _ => Results.Json(new { error = "The command line tool did not start a sign-in." }, statusCode: StatusCodes.Status502BadGateway),
        };

    private static async Task<IResult> FinishSignIn(string profile, SignIns signIns, HttpContext context)
    {
        var body = await ReadJson(context);
        var code = body?["code"]?.GetValueKind() == JsonValueKind.String ? body["code"]!.GetValue<string>().Trim() : null;

        if (!SignIns.LooksWhole(code))
        {
            // The sign-in keeps waiting, so the person can paste again. The tool itself would only ask again.
            return Results.Json(new { error = "That does not look like the whole code. Copy all of it, including the # in the middle." }, statusCode: StatusCodes.Status400BadRequest);
        }

        return await signIns.Finish(profile, code, context.RequestAborted) switch
        {
            SignInFinish.SignedIn => Results.Ok(new { signedIn = true }),
            SignInFinish.Refused => Results.Json(new { error = "The code was not accepted." }, statusCode: StatusCodes.Status422UnprocessableEntity),
            _ => Results.NotFound(),
        };
    }

    private static async Task<IResult> ReadProfile(string profile, Profiles profiles, ClaudeCli cli, HttpContext context)
    {
        if (!profiles.Exists(profile))
        {
            return Results.NotFound();
        }

        try
        {
            var (_, output) = await cli.Run(profile, ["auth", "status", "--json"], context.RequestAborted);
            return Results.Ok(new { signedIn = SignedIn(output) });
        }
        catch (ToolNotStartedException failure)
        {
            context.RequestServices.GetRequiredService<ILogger<ClaudeCli>>().LogWarning("The command line tool could not be started: {Failure}", failure.GetType().Name);
            return NotStarted();
        }
    }

    /// <summary>
    /// The models the profile's plan offers, as the tool lists them. A profile that is not there is not found; a tool
    /// that gives no list is a bad gateway, so the server keeps the models it had.
    /// </summary>
    private static async Task<IResult> ReadModels(string profile, Profiles profiles, ClaudeCli cli, IOptions<RunnerOptions> options, ILoggerFactory logs, HttpContext context)
    {
        if (!profiles.Exists(profile))
        {
            return Results.NotFound();
        }

        try
        {
            var models = await ModelList.Read(cli, profile, options.Value.WorkPath, options.Value.CommandTimeout, context.RequestAborted);

            return models is null
                ? Results.Json(new { error = "The command line tool did not list its models." }, statusCode: StatusCodes.Status502BadGateway)
                : Results.Json(new JsonObject { ["models"] = models });
        }
        catch (ToolNotStartedException failure)
        {
            logs.CreateLogger(nameof(RunnerEndpoints)).LogWarning("The command line tool could not be started: {Failure}", failure.GetType().Name);
            return NotStarted();
        }
        catch (Exception failure) when (failure is OperationCanceledException or OutputTooLargeException or IOException)
        {
            logs.CreateLogger(nameof(RunnerEndpoints)).LogWarning("Listing a profile's models was stopped: {Failure}", failure.GetType().Name);
            return Results.Json(new { error = "The command line tool did not list its models in time." }, statusCode: StatusCodes.Status504GatewayTimeout);
        }
    }

    private static async Task<IResult> DeleteProfile(string profile, Profiles profiles, SignIns signIns, Turns turns, ClaudeCli cli, ILoggerFactory logs, HttpContext context)
    {
        if (!Profiles.IsValidId(profile))
        {
            return Results.NotFound();
        }

        // Closed first, so no turn starts while it is removed; the folder goes only after the last turn has left.
        await turns.Close(profile);
        await signIns.Abandon(profile);

        if (!profiles.Exists(profile))
        {
            return Results.NotFound();
        }

        try
        {
            var (exit, _) = await cli.Run(profile, ["auth", "logout"], context.RequestAborted);
            logs.CreateLogger(nameof(RunnerEndpoints)).LogInformation("A profile signed out with exit code {ExitCode} and was removed", exit);
        }
        catch (Exception failure) when (failure is OperationCanceledException or OutputTooLargeException or IOException or ToolNotStartedException)
        {
            logs.CreateLogger(nameof(RunnerEndpoints)).LogWarning("A profile's sign-out did not finish ({Failure}); its folder is removed anyway", failure.GetType().Name);
        }

        profiles.Delete(profile);
        return Results.NoContent();
    }

    private static async Task RunTurn(string profile, Profiles profiles, Turns turns, HttpContext context)
    {
        var (request, problem) = TurnRequest.Read(await ReadJson(context));

        if (request is null)
        {
            await Results.Json(new { error = problem }, statusCode: StatusCodes.Status400BadRequest).ExecuteAsync(context);
            return;
        }

        if (!profiles.Exists(profile))
        {
            await Results.NotFound().ExecuteAsync(context);
            return;
        }

        var entry = await turns.Enter(profile, context.RequestAborted);
        using var place = entry.Place;

        if (place is null)
        {
            await (entry.IsClosed ? Results.NotFound() : Unavailable("busy", "Too many turns are running. Try again shortly.")).ExecuteAsync(context);
            return;
        }

        // The profile may have been removed while the turn waited for its place.
        if (!profiles.Exists(profile))
        {
            await Results.NotFound().ExecuteAsync(context);
            return;
        }

        try
        {
            await turns.Run(place, profile, request, Started, context.Response.Body);
        }
        catch (ToolNotStartedException failure) when (!context.Response.HasStarted)
        {
            context.RequestServices.GetRequiredService<ILogger<ClaudeCli>>().LogWarning("The command line tool could not be started: {Failure}", failure.GetType().Name);
            await NotStarted().ExecuteAsync(context);
        }
        catch (Exception failure) when (failure is OperationCanceledException or OutputTooLargeException or IOException)
        {
            context.RequestServices.GetRequiredService<ILogger<Turns>>().LogWarning("A turn was stopped: {Failure}", failure.GetType().Name);
        }

        Task Started(CancellationToken cancellation)
        {
            context.Response.ContentType = "application/x-ndjson";
            return context.Response.StartAsync(cancellation);
        }
    }

    /// <summary>True when the tool's status output says the profile is signed in.</summary>
    public static bool SignedIn(string statusOutput)
    {
        return JsonLines.Read(statusOutput) is JsonObject status && status["loggedIn"]?.GetValueKind() == JsonValueKind.True;
    }

    private static IResult Unavailable(string state, string error) =>
        Results.Json(new { error, state }, statusCode: StatusCodes.Status503ServiceUnavailable);

    private static IResult NotStarted() =>
        Results.Json(new { error = "The command line tool could not be started." }, statusCode: StatusCodes.Status502BadGateway);

    private static Task<JsonNode?> ReadJson(HttpContext context) => JsonLines.Read(context.Request.Body, context.RequestAborted);

    #endregion
}
