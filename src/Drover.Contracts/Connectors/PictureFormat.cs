namespace Drover.Contracts.Connectors;

/// <summary>
/// What a screen picture is, read from its own bytes and never from what its sender says: a PNG or a JPEG, and the
/// width and height its header gives. Reads the header only, so bytes that merely start like a picture can still be
/// broken further on.
/// </summary>
public static class PictureFormat
{
    #region Constants

    public const string Png = "image/png";

    public const string Jpeg = "image/jpeg";

    /// <summary>The most bytes of a JPEG walked to find its frame header, so junk is never read to its end.</summary>
    private const int MaxJpegHeaderBytes = 256 * 1024;

    #endregion

    #region Properties

    private static ReadOnlySpan<byte> PngSignature => [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];

    private static ReadOnlySpan<byte> JpegStart => [0xFF, 0xD8, 0xFF];

    #endregion

    #region Public Methods

    /// <summary><see cref="Png"/> or <see cref="Jpeg"/> by the bytes the picture starts with, or null for neither.</summary>
    public static string? MediaType(ReadOnlySpan<byte> bytes)
    {
        if (bytes.StartsWith(PngSignature))
        {
            return Png;
        }

        return bytes.StartsWith(JpegStart) ? Jpeg : null;
    }

    /// <summary>
    /// The width and height a PNG's header chunk or a JPEG's frame header gives, or null when the bytes are neither or
    /// say no size of at least one pixel.
    /// </summary>
    public static (int Width, int Height)? Size(ReadOnlySpan<byte> bytes) =>
        MediaType(bytes) switch
        {
            Png => PngSize(bytes),
            Jpeg => JpegSize(bytes),
            _ => null,
        };

    #endregion

    #region Reading Headers

    /// <summary>The size in the IHDR chunk, which a PNG holds first, right after its signature.</summary>
    private static (int Width, int Height)? PngSize(ReadOnlySpan<byte> bytes)
    {
        if (bytes.Length < 24 || !bytes[12..16].SequenceEqual("IHDR"u8))
        {
            return null;
        }

        return Sized(
            BinaryPrimitives.ReadInt32BigEndian(bytes[16..]),
            BinaryPrimitives.ReadInt32BigEndian(bytes[20..]));
    }

    /// <summary>
    /// The size in the first start-of-frame segment, found by walking the segments before it. Scan data, or the end
    /// of the picture, before any frame header means there is no size.
    /// </summary>
    private static (int Width, int Height)? JpegSize(ReadOnlySpan<byte> bytes)
    {
        var end = Math.Min(bytes.Length, MaxJpegHeaderBytes);
        var at = 2;

        while (at + 4 <= end)
        {
            if (bytes[at] != 0xFF)
            {
                return null;
            }

            var marker = bytes[at + 1];

            if (marker == 0xFF)
            {
                at++;
                continue;
            }

            if (marker is 0x01 or (>= 0xD0 and <= 0xD7))
            {
                at += 2;
                continue;
            }

            if (marker is 0xD9 or 0xDA)
            {
                return null;
            }

            var length = BinaryPrimitives.ReadUInt16BigEndian(bytes[(at + 2)..]);

            if (length < 2)
            {
                return null;
            }

            if (IsFrameHeader(marker))
            {
                // The segment's length, its sample precision, then its height and its width.
                return at + 9 <= end
                    ? Sized(
                        BinaryPrimitives.ReadUInt16BigEndian(bytes[(at + 7)..]),
                        BinaryPrimitives.ReadUInt16BigEndian(bytes[(at + 5)..]))
                    : null;
            }

            at += 2 + length;
        }

        return null;
    }

    /// <summary>A start-of-frame marker: C0 to CF but C4 (Huffman tables), C8 (reserved) and CC (arithmetic coding).</summary>
    private static bool IsFrameHeader(byte marker) =>
        marker is >= 0xC0 and <= 0xCF and not 0xC4 and not 0xC8 and not 0xCC;

    private static (int Width, int Height)? Sized(int width, int height) =>
        width >= 1 && height >= 1 ? (width, height) : null;

    #endregion
}
