namespace Drover.Connector.Tests;

public sealed class CellularMediaTests
{
    #region Constants

    // The realtime boundary carries 20 ms of mono PCM16 at 24 kHz.
    private const int FrameBytes = 24_000 * 2 / 50;

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Tests

    [Fact]
    public void OnlyTheActiveSessionCanQueueWholeFramesInOrder()
    {
        var audio = new MockVoice("session");
        var frame = new byte[FrameBytes];

        audio.Accept("other", 0, 0, frame).Should().BeFalse();
        audio.Accept("session", 0, 0, frame.AsSpan(1)).Should().BeFalse();
        audio.Accept("session", 0, 0, frame).Should().BeTrue();
        audio.Accept("session", 0, 0, frame).Should().BeFalse();
        audio.Interrupt();
        audio.Accept("session", 0, 1, frame).Should().BeFalse();
        audio.Read().Should().BeNull();
        audio.Underruns.Should().Be(1);
        audio.Accept("session", 1, 0, frame).Should().BeTrue();
        audio.Stop();
        audio.Accept("session", 1, 1, frame).Should().BeFalse();
        audio.Read().Should().BeNull();
    }

    [Fact]
    public void SlowPlaybackKeepsOnlyTheLastHundredMilliseconds()
    {
        var audio = new MockVoice("session");
        var frame = new byte[FrameBytes];
        for (var sequence = 0; sequence < 10; sequence++)
        {
            frame[0] = (byte)sequence;
            audio.Accept("session", 0, sequence, frame).Should().BeTrue();
        }

        audio.Overruns.Should().Be(5);
        audio.Read()![0].Should().Be(5);
    }

    [Fact]
    public async Task DeviceRecordsSeparateAudioFromVerifiedRemoteHangup()
    {
        var frame = Enumerable.Range(0, FrameBytes).Select(value => (byte)value).ToArray();
        using var device = new MemoryStream([0, .. frame, 5]);
        var received = new byte[FrameBytes];

        (await ConnectorApi.ReadCellularDeviceRecord(device, received, Token)).Should().Be(CellularDeviceRecord.Audio);
        received.Should().Equal(frame);
        (await ConnectorApi.ReadCellularDeviceRecord(device, received, Token)).Should().Be(CellularDeviceRecord.NormalEnd);
    }

    [Theory]
    [InlineData(new byte[] { })]
    [InlineData(new byte[] { 0, 5 })]
    [InlineData(new byte[] { 9 })]
    public async Task TruncatedOrUnknownDeviceRecordsAreFailures(byte[] record)
    {
        using var device = new MemoryStream(record);
        var read = () => ConnectorApi.ReadCellularDeviceRecord(device, new byte[FrameBytes], Token);

        await read.Should().ThrowAsync<Exception>();
    }

    #endregion

    #region Nested Types

    private sealed class MockVoice(string session)
    {
        #region Private Fields

        private readonly Queue<byte[]> output = [];
        private int generation;
        private int lastSequence = -1;
        private bool stopped;

        #endregion

        #region Properties

        public int Overruns { get; private set; }

        public int Underruns { get; private set; }

        #endregion

        #region Public Methods

        public bool Accept(string source, int turn, int sequence, ReadOnlySpan<byte> samples)
        {
            if (stopped || source != session || turn != generation || sequence <= lastSequence || samples.Length != FrameBytes)
            {
                return false;
            }

            if (output.Count == 5)
            {
                output.Dequeue();
                Overruns++;
            }

            output.Enqueue(samples.ToArray());
            lastSequence = sequence;
            return true;
        }

        public byte[]? Read()
        {
            if (output.TryDequeue(out var frame))
            {
                return frame;
            }

            if (!stopped)
            {
                Underruns++;
            }

            return null;
        }

        public void Interrupt()
        {
            output.Clear();
            generation++;
            lastSequence = -1;
        }

        public void Stop()
        {
            stopped = true;
            output.Clear();
        }

        #endregion
    }

    #endregion
}
