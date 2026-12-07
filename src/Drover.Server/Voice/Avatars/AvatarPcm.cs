namespace Drover.Server.Voice.Avatars;

/// <summary>
/// Converts mono PCM16 from the call's 24 kHz to the avatar's 16 kHz, keeping phase across chunks. A chunk that ends
/// halfway through a sample keeps that byte for the next one, so the samples never shift by a byte.
/// </summary>
internal sealed class AvatarPcm
{
    #region Private Fields

    private readonly short[] pending = new short[3];

    private int held;

    private byte? half;

    #endregion

    #region Public Methods

    public byte[] FromCall(ReadOnlySpan<byte> pcm)
    {
        var bytes = (half is null ? 0 : 1) + pcm.Length;
        var input = new byte[((held + (bytes / 2)) / 3) * 4];
        var written = 0;
        if (half is { } low && !pcm.IsEmpty)
        {
            Add((short)(low | (pcm[0] << 8)), input, ref written);
            pcm = pcm[1..];
            half = null;
        }

        while (pcm.Length >= 2)
        {
            Add(BinaryPrimitives.ReadInt16LittleEndian(pcm), input, ref written);
            pcm = pcm[2..];
        }

        if (pcm.Length == 1)
        {
            half = pcm[0];
        }

        return input;
    }

    public void Reset()
    {
        held = 0;
        half = null;
    }

    #endregion

    #region Private Methods

    private void Add(short sample, byte[] input, ref int written)
    {
        pending[held++] = sample;
        if (held != pending.Length)
        {
            return;
        }

        // Average over each output sample's 1.5 input samples.
        BinaryPrimitives.WriteInt16LittleEndian(input.AsSpan(written), (short)(((2 * pending[0]) + pending[1]) / 3));
        BinaryPrimitives.WriteInt16LittleEndian(input.AsSpan(written + 2), (short)((pending[1] + (2 * pending[2])) / 3));
        written += 4;
        held = 0;
    }

    #endregion
}
