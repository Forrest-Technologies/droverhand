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
        var outputLength = ((held + (bytes / 2)) / 3) * 4;
        if (outputLength == 0 && bytes == 0)
        {
            return [];
        }

        var input = new byte[outputLength];
        var written = 0;
        if (half is { } low && !pcm.IsEmpty)
        {
            Add((short)(low | (pcm[0] << 8)), input, ref written);
            pcm = pcm[1..];
            half = null;
        }

        // Complete any partial 3-sample group carried over from the previous chunk.
        while (held > 0 && pcm.Length >= 2)
        {
            Add(BinaryPrimitives.ReadInt16LittleEndian(pcm), input, ref written);
            pcm = pcm[2..];
        }

        // Bulk 3-to-2 resampling with zero per-sample branching or span slicing.
        var wholeSampleBytes = pcm.Length & ~1;
        var wholeSamples = wholeSampleBytes >> 1;
        var groups = wholeSamples / 3;
        if (groups > 0)
        {
            if (BitConverter.IsLittleEndian)
            {
                var src = MemoryMarshal.Cast<byte, short>(pcm[..(groups * 6)]);
                var dst = MemoryMarshal.Cast<byte, short>(input.AsSpan(written, groups * 4));
                var sIndex = 0;
                var dIndex = 0;
                for (var group = 0; group < groups; group++)
                {
                    int s0 = src[sIndex];
                    int s1 = src[sIndex + 1];
                    int s2 = src[sIndex + 2];
                    dst[dIndex] = (short)(((2 * s0) + s1) / 3);
                    dst[dIndex + 1] = (short)((s1 + (2 * s2)) / 3);
                    sIndex += 3;
                    dIndex += 2;
                }

                written += groups * 4;
            }
            else
            {
                var dstSpan = input.AsSpan();
                for (var group = 0; group < groups; group++)
                {
                    var offset = group * 6;
                    int s0 = BinaryPrimitives.ReadInt16LittleEndian(pcm[offset..]);
                    int s1 = BinaryPrimitives.ReadInt16LittleEndian(pcm[(offset + 2)..]);
                    int s2 = BinaryPrimitives.ReadInt16LittleEndian(pcm[(offset + 4)..]);
                    BinaryPrimitives.WriteInt16LittleEndian(dstSpan[written..], (short)(((2 * s0) + s1) / 3));
                    BinaryPrimitives.WriteInt16LittleEndian(dstSpan[(written + 2)..], (short)((s1 + (2 * s2)) / 3));
                    written += 4;
                }
            }

            pcm = pcm[(groups * 6)..];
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
