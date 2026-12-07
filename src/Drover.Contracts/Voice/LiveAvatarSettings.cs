namespace Drover.Contracts.Voice;

public sealed record LiveAvatarSettings(bool Available, bool Connected);

public sealed record SetTalkingAvatarKeyRequest(string ApiKey)
{
    public override string ToString() => nameof(SetTalkingAvatarKeyRequest);
}
