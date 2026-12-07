namespace Drover.Presentation.Tests.Chat;

/// <summary>
/// What another app shared is copied into a folder of the app's own, one item at a time: an item that cannot be read
/// leaves only itself out, and no copy is ever written past the server's file limit. Every name and word here is a
/// sample.
/// </summary>
public sealed class ShareStagingTests : IDisposable
{
    #region Private Fields

    private readonly DirectoryInfo root = Directory.CreateTempSubdirectory("drover-share-");

    #endregion

    #region Public Methods

    [Fact]
    public void An_unreadable_item_is_left_out_and_the_rest_and_the_text_still_arrive()
    {
        var bytes = "Sample words in a file"u8.ToArray();
        var readable = new ShareItem(() => new ShareItemContent("notes.txt", new MemoryStream(bytes)));
        var unreadable = new ShareItem(() => throw new IOException("The provider refused to open the item."));

        List<ShareItem> items = [readable, unreadable];
        var share = ShareStaging.Stage("Sample words from another app", items, root, null, NullLogger.Instance);

        share.Text.Should().Be("Sample words from another app");
        share.Files.Should().ContainSingle().Which.Name.Should().Be("notes.txt");
        share.Unreadable.Should().Be(1);
        share.Total.Should().Be(2);
        ShareWords.LeftOut(share.Unreadable, share.Total).Should()
            .Be("1 of 2 shared items could not be read and was left out.");
        root.GetFiles("*", SearchOption.AllDirectories).Should().ContainSingle()
            .Which.Length.Should().Be(bytes.Length);
    }

    [Fact]
    public async Task A_file_past_the_bound_stops_at_the_bound_plus_one_byte_and_is_marked_too_large()
    {
        const long Bound = 8;
        var source = new Counting(new byte[100]);
        var large = new ShareItem(() => new ShareItemContent("holiday.mov", source));

        var share = ShareStaging.Stage(string.Empty, [large], root, Bound, NullLogger.Instance);

        var copy = share.Files.Should().ContainSingle().Which;
        source.BytesRead.Should().Be(Bound + 1, "the source is never read further than one byte past the limit");
        copy.Size.Should().Be(0, "the real size is not known, so none is invented");
        root.GetFiles("*", SearchOption.AllDirectories).Should().BeEmpty("no copy past the limit is kept");

        var refused = await Assert.ThrowsAsync<DroverApiException>(() => copy.OpenRead(Bound, CancellationToken.None));
        refused.StatusCode.Should().Be(HttpStatusCode.RequestEntityTooLarge);
        var refusal = FileWords.RefusalFrom(refused.Refusal);
        refusal.Should().Be(FileRefusal.TooLarge, "the chip says the file is larger than the server takes");
    }

    [Fact]
    public void A_hostile_item_name_is_left_out_and_the_rest_and_the_text_still_arrive()
    {
        var bytes = "Sample words in a file"u8.ToArray();
        var readable = new ShareItem(() => new ShareItemContent("notes.txt", new MemoryStream(bytes)));
        var hostile = new ShareItem(() => new ShareItemContent("hostile\0name.txt", new MemoryStream(bytes)));

        List<ShareItem> items = [readable, hostile];
        var share = ShareStaging.Stage("Sample words from another app", items, root, null, NullLogger.Instance);

        share.Text.Should().Be("Sample words from another app");
        share.Files.Should().ContainSingle().Which.Name.Should().Be("notes.txt");
        share.Unreadable.Should().Be(1);
        share.Total.Should().Be(2);
        ShareWords.LeftOut(share.Unreadable, share.Total).Should()
            .Be("1 of 2 shared items could not be read and was left out.");
    }

    [Fact]
    public void A_failed_item_leaves_no_partial_file()
    {
        var broken = new ShareItem(() => new ShareItemContent("clip.mov", new BreaksAfter(3)));

        var share = ShareStaging.Stage(string.Empty, [broken], root, null, NullLogger.Instance);

        share.Files.Should().BeEmpty();
        share.Unreadable.Should().Be(1);
        root.GetFiles("*", SearchOption.AllDirectories).Should().BeEmpty("a failed item leaves no partial file");
        root.GetDirectories().Should().BeEmpty("a failed item leaves no folder either");
    }

    [Fact]
    public void Every_item_of_a_large_share_is_staged()
    {
        List<ShareItem> items = [.. Enumerable.Range(0, 150).Select(index => new ShareItem(
            () => new ShareItemContent($"sample-{index}.txt", new MemoryStream([(byte)index]))))];

        var share = ShareStaging.Stage(string.Empty, items, root, null, NullLogger.Instance);

        share.Files.Should().HaveCount(150, "no fixed count of items is dropped");
        share.Unreadable.Should().Be(0);
        share.Total.Should().Be(150);
    }

    public void Dispose()
    {
        if (root.Exists)
        {
            root.Delete(recursive: true);
        }
    }

    #endregion

    #region Nested Types

    // A shared stream that counts what is read from it, as a provider's stream does.
    private sealed class Counting(byte[] content) : MemoryStream(content)
    {
        #region Properties

        public long BytesRead { get; private set; }

        #endregion

        #region Public Methods

        public override int Read(byte[] buffer, int offset, int count)
        {
            var read = base.Read(buffer, offset, count);
            BytesRead += read;
            return read;
        }

        #endregion
    }

    // A shared stream that hands over a few bytes and then stops the way a provider does.
    private sealed class BreaksAfter(int bytes) : Stream
    {
        #region Private Fields

        private int left = bytes;

        #endregion

        #region Properties

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        #endregion

        #region Public Methods

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            if (left == 0)
            {
                throw new IOException("The provider stopped before the end of the item.");
            }

            left--;
            buffer[offset] = 1;
            return 1;
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        #endregion
    }

    #endregion
}
