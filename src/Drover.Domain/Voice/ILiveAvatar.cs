namespace Drover.Domain.Voice;

/// <summary>A JPEG from a live face and its presentation time on the provider's 90 kHz RTP clock, when known.</summary>
public sealed record LiveAvatarFrame(byte[] Jpeg, uint? RtpTimestamp = null);


/// <summary>A live face driven by the bot's mono PCM16 speech at 16 kHz.</summary>
public interface ILiveAvatar : IAsyncDisposable
{
    Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken);

    Task Interrupt(CancellationToken cancellationToken);

    IAsyncEnumerable<LiveAvatarFrame> Video(CancellationToken cancellationToken);
}
