namespace Drover.Domain.Voice;

/// <summary>
/// A JPEG from a live face and its presentation time on the provider's 90 kHz RTP clock, when known.
/// <see cref="Speaking"/> is whether the provider said the face was saying speech it had been given when this
/// picture arrived, or null for a provider that does not say.
/// </summary>
public sealed record LiveAvatarFrame(byte[] Jpeg, uint? RtpTimestamp = null, bool? Speaking = null);


/// <summary>A live face driven by the bot's mono PCM16 speech at 16 kHz.</summary>
public interface ILiveAvatar : IAsyncDisposable
{
    Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken);

    Task Interrupt(CancellationToken cancellationToken);

    IAsyncEnumerable<LiveAvatarFrame> Video(CancellationToken cancellationToken);
}
