namespace Drover.Server.Voice.Avatars;

internal static class TalkingAvatarEndpoints
{
    #region Public Methods

    public static void MapTalkingAvatarEndpoints(this RouteGroupBuilder voice)
    {
        var avatar = voice.MapGroup("/talking-avatar").RequireSpaceRole(MembershipRole.Admin);
        avatar.MapGet("/", Settings).WithName("GetTalkingAvatarSettings");
        avatar.MapPut("/key", Save).WithName("SaveTalkingAvatarKey");
        avatar.MapDelete("/key", Disconnect).WithName("DeleteTalkingAvatarKey");
    }

    #endregion

    #region Endpoints

    private static async Task<Ok<LiveAvatarSettings>> Settings(HttpContext context, AvatarKeys keys)
    {
        var access = context.GetSpaceAccess();
        var connected = keys.Available
            && await keys.Connected(access.SpaceId, access.UserId, SecretKind.TalkingAvatarKey, context.RequestAborted);
        return TypedResults.Ok(new LiveAvatarSettings(keys.Available, connected));
    }

    private static async Task<Results<Ok<LiveAvatarSettings>, ProblemHttpResult>> Save(
        SetTalkingAvatarKeyRequest request, HttpContext context, AvatarKeys keys, TalkingAvatarProvider provider)
    {
        if (!keys.Available)
        {
            return TypedResults.Problem(title: AvatarKeys.Unavailable, statusCode: StatusCodes.Status400BadRequest);
        }

        if (AvatarKeys.ReadKey(request.ApiKey) is not { } key)
        {
            return TypedResults.Problem(title: "Paste a Talking Avatar API key.", statusCode: StatusCodes.Status400BadRequest);
        }

        if (await provider.CheckKey(key, context.RequestAborted) is { } problem)
        {
            return TypedResults.Problem(title: problem, statusCode: StatusCodes.Status400BadRequest);
        }

        var access = context.GetSpaceAccess();
        await keys.Save(access.SpaceId, access.UserId, SecretKind.TalkingAvatarKey, key, context.RequestAborted);
        return TypedResults.Ok(new LiveAvatarSettings(Available: true, Connected: true));
    }

    private static async Task<Ok<LiveAvatarSettings>> Disconnect(HttpContext context, AvatarKeys keys)
    {
        var access = context.GetSpaceAccess();
        await keys.Disconnect(access.SpaceId, access.UserId, SecretKind.TalkingAvatarKey, context.RequestAborted);
        return TypedResults.Ok(new LiveAvatarSettings(keys.Available, Connected: false));
    }

    #endregion
}
