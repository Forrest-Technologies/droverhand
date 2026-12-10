namespace Drover.Client.Tests;

public sealed class VoiceCallBinaryTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    #endregion

    #region Public Methods

    [Theory]
    [InlineData(null, null)]
    [InlineData(4L, null)]
    [InlineData(null, 250)]
    [InlineData(7L, 1420)]
    public void Binary_avatar_frames_round_trip_with_optional_timing_metadata(long? answer, int? audioMs)
    {
        byte[] jpeg = [0xFF, 0xD8, 0xFF, 0xE0, 0x12, 0x34, 0x56, 0x78, 0xFF, 0xD9];
        var buffer = new byte[VoiceCallBinary.MeasureAvatarFrame(jpeg.Length, answer, audioMs)];

        var written = VoiceCallBinary.WriteAvatarFrame(buffer, jpeg, answer, audioMs);

        written.Should().Be(buffer.Length);
        VoiceCallBinary.TryReadAvatarFrame(buffer, out var decoded, out var decodedAnswer, out var decodedAudioMs)
            .Should().BeTrue();
        decoded.ToArray().Should().Equal(jpeg);
        decodedAnswer.Should().Be(answer);
        decodedAudioMs.Should().Be(audioMs);
    }

    [Fact]
    public void Raw_pcm_audio_and_truncated_frames_are_not_misread_as_binary_avatar_frames()
    {
        var pcm = new byte[960];
        for (var index = 0; index < pcm.Length; index++)
        {
            pcm[index] = (byte)(index & 0xFF);
        }

        VoiceCallBinary.TryReadAvatarFrame(pcm, out _, out _, out _).Should().BeFalse();

        byte[] jpeg = [0xFF, 0xD8, 0xFF, 0xD9];
        var valid = new byte[VoiceCallBinary.MeasureAvatarFrame(jpeg.Length, 1, 100)];
        VoiceCallBinary.WriteAvatarFrame(valid, jpeg, 1, 100);
        VoiceCallBinary.TryReadAvatarFrame(valid.AsSpan(0, valid.Length - 1), out _, out _, out _).Should().BeFalse();

        // Unknown flag bits are rejected.
        var badFlags = valid.ToArray();
        badFlags[8] = 0x80;
        VoiceCallBinary.TryReadAvatarFrame(badFlags, out _, out _, out _).Should().BeFalse();
    }

    [Fact]
    public void Binary_avatar_frames_are_substantially_smaller_than_base64_json_frames()
    {
        var jpeg = new byte[32 * 1024];
        new Random(42).NextBytes(jpeg);
        var binaryLength = VoiceCallBinary.MeasureAvatarFrame(jpeg.Length, 3, 450);
        var jsonLength = JsonSerializer.SerializeToUtf8Bytes(
            new VoiceCallFrame(VoiceCallMessages.AvatarFrame) { Jpeg = jpeg, AvatarAnswer = 3, AvatarAudioMs = 450 },
            json).Length;

        binaryLength.Should().BeLessThan(jsonLength * 80 / 100, "binary framing removes the 33% Base64 expansion");
    }

    [Fact]
    public async Task Voice_call_in_binary_video_mode_reads_binary_avatar_frames_json_avatar_frames_and_pcm_audio()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var socket = new FeedSocket();
        byte[] binaryJpeg = [0xFF, 0xD8, 0xFF, 0x01, 0x02];
        var packed = new byte[VoiceCallBinary.MeasureAvatarFrame(binaryJpeg.Length, 2, 320)];
        VoiceCallBinary.WriteAvatarFrame(packed, binaryJpeg, 2, 320);

        socket.Enqueue(WebSocketMessageType.Binary, packed);
        socket.Enqueue(WebSocketMessageType.Binary, [10, 0, 20, 0, 30, 0]);
        socket.Enqueue(WebSocketMessageType.Text, JsonSerializer.SerializeToUtf8Bytes(
            new VoiceCallFrame(VoiceCallMessages.AvatarFrame) { Jpeg = [9, 8, 7] },
            json));
        socket.Enqueue(WebSocketMessageType.Text, JsonSerializer.SerializeToUtf8Bytes(
            new VoiceCallFrame(VoiceCallMessages.Ended) { Reason = VoiceCallEndReasons.HungUp },
            json));

        await using var call = new VoiceCall(socket, binaryVideo: true);
        List<VoiceCallEvent> received = [];
        await foreach (var happened in call.Read(cancellation))
        {
            received.Add(happened);
        }

        received.Should().HaveCount(4);
        var binaryFrame = received[0].Should().BeOfType<VoiceCallAvatarFrame>().Subject;
        binaryFrame.Jpeg.Should().Equal(binaryJpeg);
        binaryFrame.Answer.Should().Be(2);
        binaryFrame.AudioMs.Should().Be(320);

        var audio = received[1].Should().BeOfType<VoiceCallAudio>().Subject;
        audio.Samples.ToArray().Should().Equal(10, 0, 20, 0, 30, 0);

        var jsonFrame = received[2].Should().BeOfType<VoiceCallAvatarFrame>().Subject;
        jsonFrame.Jpeg.Should().Equal(9, 8, 7);

        received[3].Should().BeOfType<VoiceCallEnded>();
    }

    [Fact]
    public async Task Each_avatar_picture_is_acknowledged_once_the_reader_comes_back_for_more()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var socket = new FeedSocket();
        byte[] jpeg = [0xFF, 0xD8, 0xFF, 0x01];
        var packed = new byte[VoiceCallBinary.MeasureAvatarFrame(jpeg.Length, null, null)];
        VoiceCallBinary.WriteAvatarFrame(packed, jpeg, null, null);
        socket.Enqueue(WebSocketMessageType.Binary, packed);
        socket.Enqueue(WebSocketMessageType.Binary, [10, 0, 20, 0]);
        socket.Enqueue(WebSocketMessageType.Binary, packed);
        socket.Enqueue(WebSocketMessageType.Text, JsonSerializer.SerializeToUtf8Bytes(
            new VoiceCallFrame(VoiceCallMessages.Ended) { Reason = VoiceCallEndReasons.HungUp },
            json));

        await using var call = new VoiceCall(socket, binaryVideo: true, avatarAcks: true);
        List<int> acknowledgedWhenRead = [];
        await foreach (var happened in call.Read(cancellation))
        {
            acknowledgedWhenRead.Add(socket.Sent.Count);
        }

        acknowledgedWhenRead.Should().Equal([0, 1, 1, 2], "a picture is acknowledged after it was handled, and audio is not");
        socket.Sent.Select(sent => JsonSerializer.Deserialize<VoiceCallFrame>(sent, json))
            .Should().BeEquivalentTo(
                [
                    new VoiceCallFrame(VoiceCallMessages.AvatarAck) { Frames = 1 },
                    new VoiceCallFrame(VoiceCallMessages.AvatarAck) { Frames = 2 },
                ],
                options => options.WithStrictOrdering());
    }

    [Fact]
    public async Task An_acknowledgement_that_failed_is_sent_with_the_next_picture()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var socket = new FeedSocket { SendsToFail = 1 };
        var packed = PackedPicture();
        socket.Enqueue(WebSocketMessageType.Binary, packed);
        socket.Enqueue(WebSocketMessageType.Binary, packed);

        await using var call = new VoiceCall(socket, binaryVideo: true, avatarAcks: true);
        await foreach (var happened in call.Read(cancellation))
        {
            happened.Should().NotBeNull();
        }

        socket.Sent.Select(sent => JsonSerializer.Deserialize<VoiceCallFrame>(sent, json))
            .Should().BeEquivalentTo([new VoiceCallFrame(VoiceCallMessages.AvatarAck) { Frames = 2 }]);
    }

    [Fact]
    public async Task An_acknowledgement_that_failed_is_sent_when_reading_starts_again_with_no_new_picture()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var socket = new FeedSocket { SendsToFail = 1 };
        socket.Enqueue(WebSocketMessageType.Binary, PackedPicture());

        await using var call = new VoiceCall(socket, binaryVideo: true, avatarAcks: true);
        await foreach (var happened in call.Read(cancellation))
        {
            happened.Should().NotBeNull();
        }

        socket.Sent.Should().BeEmpty("the only send was made to fail");

        await foreach (var happened in call.Read(cancellation))
        {
            happened.Should().NotBeNull();
        }

        socket.Sent.Select(sent => JsonSerializer.Deserialize<VoiceCallFrame>(sent, json))
            .Should().BeEquivalentTo([new VoiceCallFrame(VoiceCallMessages.AvatarAck) { Frames = 1 }]);
    }

    [Fact]
    public async Task Without_asking_for_it_no_avatar_picture_is_acknowledged()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var socket = new FeedSocket();
        byte[] jpeg = [0xFF, 0xD8, 0xFF, 0x01];
        var packed = new byte[VoiceCallBinary.MeasureAvatarFrame(jpeg.Length, null, null)];
        VoiceCallBinary.WriteAvatarFrame(packed, jpeg, null, null);
        socket.Enqueue(WebSocketMessageType.Binary, packed);

        await using var call = new VoiceCall(socket, binaryVideo: true);
        await foreach (var happened in call.Read(cancellation))
        {
            happened.Should().NotBeNull();
        }

        socket.Sent.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private static byte[] PackedPicture()
    {
        byte[] jpeg = [0xFF, 0xD8, 0xFF, 0x01];
        var packed = new byte[VoiceCallBinary.MeasureAvatarFrame(jpeg.Length, null, null)];
        VoiceCallBinary.WriteAvatarFrame(packed, jpeg, null, null);
        return packed;
    }

    #endregion

    #region Nested Types

    private sealed class FeedSocket : WebSocket
    {
        #region Private Fields

        private readonly Queue<(WebSocketMessageType Type, byte[] Payload)> incoming = [];

        #endregion

        #region Properties

        public List<byte[]> Sent { get; } = [];

        /// <summary>How many of the next sends fail as a cancelled one does, leaving the socket usable.</summary>
        public int SendsToFail { get; set; }

        #endregion

        #region Public Methods

        public void Enqueue(WebSocketMessageType type, byte[] payload) => incoming.Enqueue((type, payload));

        #endregion

        #region Overrides

        public override WebSocketCloseStatus? CloseStatus => null;

        public override string? CloseStatusDescription => null;

        public override WebSocketState State => WebSocketState.Open;

        public override string? SubProtocol => null;

        public override void Abort()
        {
        }

        public override Task CloseAsync(WebSocketCloseStatus closeStatus, string? statusDescription, CancellationToken cancellationToken) =>
            Task.CompletedTask;

        public override Task CloseOutputAsync(WebSocketCloseStatus closeStatus, string? statusDescription, CancellationToken cancellationToken) =>
            Task.CompletedTask;

        public override void Dispose()
        {
        }

        public override Task<WebSocketReceiveResult> ReceiveAsync(ArraySegment<byte> buffer, CancellationToken cancellationToken)
        {
            if (incoming.Count == 0)
            {
                return Task.FromResult(new WebSocketReceiveResult(0, WebSocketMessageType.Close, true));
            }

            var (type, payload) = incoming.Dequeue();
            payload.AsSpan().CopyTo(buffer.AsSpan());
            return Task.FromResult(new WebSocketReceiveResult(payload.Length, type, true));
        }

        public override Task SendAsync(
            ArraySegment<byte> buffer, WebSocketMessageType messageType, bool endOfMessage, CancellationToken cancellationToken)
        {
            if (SendsToFail > 0)
            {
                SendsToFail--;
                return Task.FromCanceled(new CancellationToken(canceled: true));
            }

            Sent.Add([.. buffer]);
            return Task.CompletedTask;
        }

        #endregion
    }

    #endregion
}
