namespace Drover.Server.Voice.Avatars;

/// <summary>Opens the bot's selected live face with the space's matching provider credential.</summary>
internal sealed class CallAvatars(AvatarKeys keys, SimliProvider simli, TalkingAvatarProvider talkingAvatar)
{
    #region Private Fields

    private int occupied;

    #endregion

    #region Public Methods

    public CallAvatar? ForCall(CallPlan plan, ILogger logger, AvatarVideoLimits? limits = null)
    {
        if (!keys.Available)
        {
            return null;
        }

        if (plan.TalkingAvatarId is { } avatar)
        {
            return Create(plan, SecretKind.TalkingAvatarKey,
                (key, token) => talkingAvatar.Open(
                    key,
                    avatar,
                    address => !PrivateAddresses.Contains(address),
                    token,
                    limits),
                logger);
        }

        return plan.SimliFaceId is { } face
            ? Create(plan, SecretKind.SimliKey,
                (key, token) => simli.Open(
                    key,
                    face,
                    address => !PrivateAddresses.Contains(address),
                    token,
                    limits),
                logger)
            : null;
    }

    #endregion

    #region Private Methods

    private CallAvatar Create(
        CallPlan plan,
        SecretKind kind,
        Func<string, CancellationToken, Task<ILiveAvatar>> open,
        ILogger logger) =>
        new(async (show, cancellationToken) =>
        {
            if (Interlocked.CompareExchange(ref occupied, 1, 0) != 0)
            {
                return;
            }

            try
            {
                if (await keys.Reveal(plan.SpaceId, plan.UserId, kind, cancellationToken) is not { } key)
                {
                    return;
                }

                await using var avatar = await open(key, cancellationToken);
                await show(avatar, cancellationToken);
            }
            finally
            {
                Volatile.Write(ref occupied, 0);
            }
        }, logger);

    #endregion
}
