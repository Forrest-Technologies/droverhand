namespace Drover.Server.Push;

/// <summary>
/// Opt-in Expo registration, separate from Web Push. Both routes need a signed-in person. The installation id is a
/// UUID bound to that person. The token is accepted and never returned.
/// </summary>
public static class ExpoPushEndpoints
{
    #region Public Methods

    public static IEndpointRouteBuilder MapExpoPushEndpoints(this RouteGroupBuilder api)
    {
        var expo = api.MapGroup("/push/expo").RequireAuthorization();
        expo.MapPut("/", TurnOn).WithName("TurnOnExpoPush")
            .WithBodyLimit(RequestLimits.Account)
            .WithSummary("Wakes this Expo installation for the signed-in person from now on.");
        expo.MapDelete("/{installationId:guid}", TurnOff).WithName("TurnOffExpoPush")
            .WithSummary("Stops waking this Expo installation for the signed-in person.");
        return api;
    }

    #endregion

    #region Endpoints

    private static async Task<Results<NoContent, NotFound, ValidationProblem>> TurnOn(
        ExpoPushDeviceRequest device,
        HttpContext context,
        ExpoPushService expo)
    {
        if (!expo.IsAllowed)
        {
            return TypedResults.NotFound();
        }

        return await expo.TurnOn(context.User.GetUserId(), device, context.RequestAborted)
            ? TypedResults.NoContent()
            : TypedResults.ValidationProblem(new Dictionary<string, string[]>
            {
                [nameof(ExpoPushDeviceRequest.Token)] = ["This is not an Expo push token the server can use."],
            });
    }

    private static async Task<Results<NoContent, NotFound>> TurnOff(
        Guid installationId,
        HttpContext context,
        ExpoPushService expo)
    {
        if (!expo.IsAllowed)
        {
            return TypedResults.NotFound();
        }

        await expo.TurnOff(context.User.GetUserId(), installationId, context.RequestAborted);
        return TypedResults.NoContent();
    }

    #endregion
}
