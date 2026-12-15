namespace Drover.Connector.Tests;

/// <summary>
/// <see cref="PictureFormat"/> against the headers of tiny pictures written here byte by byte, as an encoder lays
/// them out: a PNG's signature and header chunk, and a JPEG's segments up to its frame header.
/// </summary>
public sealed class PictureFormatTests
{
    #region Tests

    [Fact]
    public void A_png_is_known_by_its_signature_and_sized_by_its_header_chunk()
    {
        var png = Png(1280, 720);

        PictureFormat.MediaType(png).Should().Be(PictureFormat.Png);
        PictureFormat.Size(png).Should().Be((1280, 720));
    }

    [Theory]
    [InlineData(0xC0)]
    [InlineData(0xC1)]
    [InlineData(0xC2)]
    public void A_jpeg_is_known_by_its_start_and_sized_by_its_frame_header(byte frame)
    {
        var jpeg = Jpeg(640, 360, frame);

        PictureFormat.MediaType(jpeg).Should().Be(PictureFormat.Jpeg);
        PictureFormat.Size(jpeg).Should().Be((640, 360));
    }

    [Fact]
    public void Tables_and_fill_bytes_before_the_frame_header_are_walked_past()
    {
        byte[] huffman = [0xFF, 0xC4, 0x00, 0x05, 0x00, 0x01, 0x02];
        byte[] fill = [0xFF, 0xFF];
        var jpeg = Jpeg(256, 1280, 0xC0, [.. huffman, .. fill]);

        PictureFormat.Size(jpeg).Should().Be((256, 1280), "Huffman tables are not a frame header, and fill bytes are no segment");
    }

    [Fact]
    public void Bytes_that_are_no_picture_have_no_type_and_no_size()
    {
        byte[] junk = [0x47, 0x49, 0x46, 0x38, 0x39, 0x61, 1, 0, 1, 0];

        PictureFormat.MediaType(junk).Should().BeNull();
        PictureFormat.Size(junk).Should().BeNull();
        PictureFormat.MediaType([]).Should().BeNull();
        PictureFormat.Size(new byte[1024]).Should().BeNull();
    }

    [Fact]
    public void A_header_that_is_cut_short_or_says_no_size_gives_no_size()
    {
        PictureFormat.Size(Png(800, 600).AsSpan(..20)).Should().BeNull("the header chunk is cut");
        PictureFormat.Size(Png(0, 600)).Should().BeNull();
        PictureFormat.Size(Png(-1, 600)).Should().BeNull();
        PictureFormat.Size(Jpeg(800, 600, 0xC0).AsSpan(..^8)).Should().BeNull("the frame header is cut");
        PictureFormat.Size(Jpeg(0, 600, 0xC0)).Should().BeNull();

        byte[] scanFirst = [0xFF, 0xD8, 0xFF, 0xDA, 0x00, 0x02, 0xFF, 0xD9];
        PictureFormat.MediaType(scanFirst).Should().Be(PictureFormat.Jpeg);
        PictureFormat.Size(scanFirst).Should().BeNull("scan data before any frame header gives no size");

        var notIhdr = Png(800, 600);
        "IDAT"u8.CopyTo(notIhdr.AsSpan(12));
        PictureFormat.Size(notIhdr).Should().BeNull("a PNG's size is in its header chunk and nowhere else");
    }

    #endregion

    #region Private Methods

    /// <summary>A PNG's signature and its 13-byte IHDR chunk, with a zero checksum, which is not read.</summary>
    private static byte[] Png(int width, int height)
    {
        var png = new byte[33];
        byte[] signature = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
        signature.CopyTo(png, 0);
        BinaryPrimitives.WriteInt32BigEndian(png.AsSpan(8), 13);
        "IHDR"u8.CopyTo(png.AsSpan(12));
        BinaryPrimitives.WriteInt32BigEndian(png.AsSpan(16), width);
        BinaryPrimitives.WriteInt32BigEndian(png.AsSpan(20), height);
        png[24] = 8;
        png[25] = 2;
        return png;
    }

    /// <summary>
    /// A JPEG's start, a JFIF segment, <paramref name="before"/>, and a frame header of one component, ended by the
    /// end-of-picture marker.
    /// </summary>
    private static byte[] Jpeg(int width, int height, byte frame, byte[]? before = null)
    {
        byte[] start = [0xFF, 0xD8];
        byte[] jfif = [0xFF, 0xE0, 0x00, 0x10, .. "JFIF\0"u8, 0x01, 0x01, 0x00, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00];
        var header = new byte[13];
        header[0] = 0xFF;
        header[1] = frame;
        BinaryPrimitives.WriteUInt16BigEndian(header.AsSpan(2), 11);
        header[4] = 8;
        BinaryPrimitives.WriteUInt16BigEndian(header.AsSpan(5), (ushort)height);
        BinaryPrimitives.WriteUInt16BigEndian(header.AsSpan(7), (ushort)width);
        header[9] = 1;
        header[10] = 1;
        header[11] = 0x11;
        header[12] = 0;
        byte[] end = [0xFF, 0xD9];
        return [.. start, .. jfif, .. before ?? [], .. header, .. end];
    }

    #endregion
}
