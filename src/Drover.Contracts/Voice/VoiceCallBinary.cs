namespace Drover.Contracts.Voice;

/// <summary>
/// Compact binary framing for live avatar JPEG frames over the call WebSocket. Eliminates Base64 expansion (+33%)
/// and JSON serialization on every video frame while remaining unambiguously distinct from raw PCM16 audio frames.
/// </summary>
public static class VoiceCallBinary
{
    #region Constants

    /// <summary>Query value requesting binary avatar video frames on the call WebSocket.</summary>
    public const string QueryKey = "vf";

    public const string BinaryFormat = "bin";

    private const byte HasAnswerFlag = 0x01;

    private const byte HasAudioMsFlag = 0x02;

    private const int MagicLength = 8;

    private const int FixedHeaderLength = MagicLength + 1 + 4;

    private static ReadOnlySpan<byte> Magic => [0x44, 0x52, 0x56, 0x46, 0x00, 0x01, 0xFA, 0xCE];

    #endregion

    #region Public Methods

    public static int MeasureAvatarFrame(int jpegLength, long? answer, int? audioMs) =>
        FixedHeaderLength
        + (answer.HasValue ? 8 : 0)
        + (audioMs.HasValue ? 4 : 0)
        + jpegLength;

    public static int WriteAvatarFrame(Span<byte> destination, ReadOnlySpan<byte> jpeg, long? answer, int? audioMs)
    {
        Magic.CopyTo(destination);
        byte flags = 0;
        if (answer.HasValue)
        {
            flags |= HasAnswerFlag;
        }

        if (audioMs.HasValue)
        {
            flags |= HasAudioMsFlag;
        }

        destination[MagicLength] = flags;
        BinaryPrimitives.WriteInt32LittleEndian(destination[(MagicLength + 1)..], jpeg.Length);

        var offset = FixedHeaderLength;
        if (answer is { } answerValue)
        {
            BinaryPrimitives.WriteInt64LittleEndian(destination[offset..], answerValue);
            offset += 8;
        }

        if (audioMs is { } audioMsValue)
        {
            BinaryPrimitives.WriteInt32LittleEndian(destination[offset..], audioMsValue);
            offset += 4;
        }

        jpeg.CopyTo(destination[offset..]);
        return offset + jpeg.Length;
    }

    public static bool TryReadAvatarFrame(
        ReadOnlySpan<byte> frame, out ReadOnlySpan<byte> jpeg, out long? answer, out int? audioMs)
    {
        jpeg = default;
        answer = null;
        audioMs = null;

        if (frame.Length <= FixedHeaderLength || !frame[..MagicLength].SequenceEqual(Magic))
        {
            return false;
        }

        var flags = frame[MagicLength];
        if ((flags & ~(HasAnswerFlag | HasAudioMsFlag)) != 0)
        {
            return false;
        }

        var jpegLength = BinaryPrimitives.ReadInt32LittleEndian(frame[(MagicLength + 1)..]);
        if (jpegLength <= 0)
        {
            return false;
        }

        var offset = FixedHeaderLength;
        var hasAnswer = (flags & HasAnswerFlag) != 0;
        var hasAudioMs = (flags & HasAudioMsFlag) != 0;
        var required = offset + (hasAnswer ? 8 : 0) + (hasAudioMs ? 4 : 0) + jpegLength;
        if (required != frame.Length)
        {
            return false;
        }

        if (hasAnswer)
        {
            answer = BinaryPrimitives.ReadInt64LittleEndian(frame[offset..]);
            offset += 8;
        }

        if (hasAudioMs)
        {
            audioMs = BinaryPrimitives.ReadInt32LittleEndian(frame[offset..]);
            offset += 4;
        }

        jpeg = frame.Slice(offset, jpegLength);
        return true;
    }

    #endregion
}
