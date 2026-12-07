namespace Drover.Server.Voice.Avatars;

internal static class SimliEndpoints
{
    #region Public Methods

    public static void MapSimliEndpoints(this RouteGroupBuilder voice)
    {
        var simli = voice.MapGroup("/simli").RequireSpaceRole(MembershipRole.Admin);
        simli.MapGet("/", Settings).WithName("GetSimliSettings");
        simli.MapPut("/key", Save).WithName("SaveSimliKey");
        simli.MapDelete("/key", Disconnect).WithName("DeleteSimliKey");
        simli.MapGet("/faces", Faces).WithName("ListSimliFaces");
    }

    #endregion

    #region Endpoints

    private static async Task<Ok<SimliSettings>> Settings(HttpContext context, SimliConnection connection)
    {
        var access = context.GetSpaceAccess();
        return TypedResults.Ok(await connection.Settings(access.SpaceId, access.UserId, context.RequestAborted));
    }

    private static async Task<Results<Ok<SimliSettings>, ProblemHttpResult>> Save(
        SetSimliKeyRequest request, HttpContext context, SimliConnection connection)
    {
        var access = context.GetSpaceAccess();
        var problem = await connection.Save(access.SpaceId, access.UserId, request.ApiKey, context.RequestAborted);
        return problem is null
            ? TypedResults.Ok(new SimliSettings(Available: true, Connected: true))
            : TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
    }

    private static async Task<Ok<SimliSettings>> Disconnect(HttpContext context, SimliConnection connection)
    {
        var access = context.GetSpaceAccess();
        return TypedResults.Ok(await connection.Disconnect(access.SpaceId, access.UserId, context.RequestAborted));
    }

    private static async Task<Results<Ok<IReadOnlyList<SimliFace>>, ProblemHttpResult>> Faces(
        HttpContext context, SimliConnection connection)
    {
        var access = context.GetSpaceAccess();
        var (faces, problem) = await connection.Faces(access.SpaceId, access.UserId, context.RequestAborted);
        return problem is null
            ? TypedResults.Ok(faces)
            : TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
    }

    #endregion
}
