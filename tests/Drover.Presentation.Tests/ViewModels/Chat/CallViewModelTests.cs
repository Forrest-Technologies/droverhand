namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// A live call, against a scripted server side: each state has its word, talking over the bot stops its voice at
/// once and tells the server how much was heard, the microphone is ignored for a moment where the device cancels no
/// echo, mute sends nothing, and a call that cannot start says why in the server's sentence.
/// </summary>
public sealed class CallViewModelTests : VoiceTest
{
    #region Private Fields

    private static readonly Guid threadId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000e1");

    private static readonly BotSummary bot = new(
        Guid.Parse("0196f1a0-0000-7000-8000-0000000000e2"), "Sample bot", "sample-bot", "Sample instructions", ConnectionId, "sample-model", "active");

    private static readonly BotSummary facedBot = bot with { Avatar = new BotAvatarBody(null, null, LiveFace: true) };

    private static readonly string callPath = $"{Space}/threads/{threadId}/call";

    private readonly ScriptedCall line = new();

    private readonly List<string> announced = [];

    private Uri? connectedTo;

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_call_button_shows_where_something_can_listen_or_hold_a_call()
    {
        Offer(speak: Filled("sample-tts"));
        var model = await Opened();
        model.OffersCall.Should().BeFalse("nothing listens and nothing holds a call");

        Offer(listen: Filled("sample-whisper"));
        await Voice.Refresh();
        model.OffersCall.Should().BeTrue("the microphone button shows, so Call does");

        Offer(live: Filled("sample-realtime"));
        await Voice.Refresh();
        model.OffersCall.Should().BeTrue();

        Capture.IsAvailable = false;
        model.OffersCall.Should().BeFalse("this device cannot record");
    }

    [Fact]
    public async Task Without_a_live_model_the_press_says_what_is_missing_and_starts_nothing()
    {
        Offer(listen: Filled("sample-whisper"));
        Server.Refuse("GET", callPath, HttpStatusCode.Conflict, "Calls need a live voice model or a speech model.");
        var model = await Opened();

        await model.Start(bot, threadId);

        model.State.Should().Be(CallState.NotStarted);
        model.StateWord.Should().BeEmpty();
        model.Problem.Should().Be("Calls need a live voice model or a speech model.");
        model.NeedsModel.Should().BeTrue();
        model.InCall.Should().BeFalse();
        connectedTo.Should().BeNull("nothing is opened");
        Capture.Listening.Should().BeFalse("the microphone is not asked for");

        model.Close();
        model.Active.Should().BeFalse();
    }

    [Fact]
    public async Task A_bot_still_working_refuses_the_call_in_the_servers_sentence_without_a_link_to_models()
    {
        Offer(live: Filled("sample-realtime"));
        Server.Refuse("GET", callPath, HttpStatusCode.Conflict, "The bot is still working in this conversation. Call when it has finished.");
        var model = await Opened();

        await model.Start(bot, threadId);

        model.Problem.Should().Be("The bot is still working in this conversation. Call when it has finished.");
        model.NeedsModel.Should().BeFalse();
    }

    [Fact]
    public async Task Video_call_shows_only_for_a_bot_with_a_live_face_on_a_device_that_shows_it()
    {
        var model = await Opened();
        model.OffersVideoWith(facedBot).Should().BeTrue();
        model.OffersVideoWith(bot).Should().BeFalse("the bot has no live face");

        var still = await Opened(showsVideo: false);
        still.OffersVideoWith(facedBot).Should().BeFalse("this device does not show moving pictures");
    }

    [Fact]
    public async Task Call_is_a_voice_call_even_with_a_bot_that_has_a_live_face()
    {
        var model = await Connected(facedBot);

        connectedTo!.Query.Should().NotContain("avatar");
        model.VideoOn.Should().BeFalse();
        model.VideoLabel.Should().Be(VoiceWords.TurnVideoOn);
    }

    [Fact]
    public async Task Video_call_asks_for_the_live_face()
    {
        var model = await Connected(facedBot, video: true);

        connectedTo!.Query.Should().Contain("avatar=1");
        model.VideoOn.Should().BeTrue();
        model.VideoLabel.Should().Be(VoiceWords.TurnVideoOff);
    }

    [Fact]
    public async Task Video_call_from_a_narrow_client_asks_for_narrow_frames()
    {
        var model = await Connected(facedBot, video: true, narrowVideo: true);

        connectedTo!.Query.Should().Contain("avatar=1").And.Contain("video=narrow");
        model.VideoOn.Should().BeTrue();
    }

    [Fact]
    public async Task The_video_switches_on_and_off_during_the_call_without_hanging_up()
    {
        var model = await Ready(facedBot);

        await model.ToggleVideo();
        model.VideoOn.Should().BeTrue();
        line.FramesSent.Select(frame => frame.Type).Should().Equal(VoiceCallMessages.VideoOn);
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [1, 2, 3] });
        await Until(() => model.AvatarFrame is not null);

        // The server is told the picture was shown, so it sends the next one only as fast as this device shows them.
        await Until(() => line.AvatarAcks.Count == 1);
        line.AvatarAcks.Should().Equal(1);

        await model.ToggleVideo();
        model.VideoOn.Should().BeFalse();
        model.AvatarFrame.Should().BeNull("the bot's picture stands in again");
        line.FramesSent.Select(frame => frame.Type).Should().Equal(VoiceCallMessages.VideoOn, VoiceCallMessages.VideoOff);

        // A picture already on its way when the video went off is not shown.
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [4, 5, 6] });
        line.Play(1, 2, 3, 4);
        await Until(() => model.State is CallState.Speaking);
        model.AvatarFrame.Should().BeNull();
        model.InCall.Should().BeTrue();

        // Pressing Video call during a voice call turns the video on.
        await model.Start(facedBot, threadId, video: true);
        model.VideoOn.Should().BeTrue();
        line.FramesSent.Select(frame => frame.Type).Should().Equal(VoiceCallMessages.VideoOn, VoiceCallMessages.VideoOff, VoiceCallMessages.VideoOn);
        Server.Requests.Count(request => request.Path == callPath).Should().Be(1, "no second call is started");
    }

    [Fact]
    public async Task A_bot_without_a_live_face_has_no_video_to_switch()
    {
        var model = await Ready();

        await model.ToggleVideo();

        model.VideoOn.Should().BeFalse();
        line.FramesSent.Should().BeEmpty();
    }

    [Fact]
    public async Task Avatar_frames_and_unavailability_preserve_the_live_voice_call()
    {
        var model = await Connected(facedBot, video: true);
        Capture.Listening.Should().BeFalse();
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [1, 2, 3] });
        await Until(() => model.AvatarFrame is not null);
        model.State.Should().Be(CallState.Connecting);
        Capture.Listening.Should().BeFalse();
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        line.Play(1, 2, 3, 4);

        await Until(() => model.AvatarFrame is not null && model.State is CallState.Speaking);
        model.AvatarFrame.Should().Equal(1, 2, 3);
        Playback.Output!.Queued.Should().BeEmpty("the voice waits for the face to start saying it");

        line.Say(new(VoiceCallMessages.AvatarUnavailable));
        await Until(() => model.AvatarNote is not null);
        Playback.Output!.Queued.Should().ContainSingle("with no face to wait for, the voice plays");
        model.AvatarFrame.Should().BeNull();
        model.AvatarNote.Should().Be(VoiceWords.AvatarUnavailable);
        model.VideoOn.Should().BeFalse("the camera button can ask for the video again");
        model.InCall.Should().BeTrue();
        model.Problem.Should().BeNull();
    }

    [Fact]
    public async Task An_answers_voice_waits_for_the_live_face_to_start_saying_it()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        line.Play(new byte[4800]);
        line.Play(new byte[4800]);
        await Until(() => model.State is CallState.Speaking);
        var speaker = Playback.Output!;

        // The provider reports speech separately from video. An unmarked picture can already be moving.
        await ReceivePicture(2, null, null, model);
        model.AvatarFrame.Should().Equal(1);
        speaker.Queued.Should().BeEmpty();

        // Its first picture of the answer starts the voice, with all that arrived meanwhile, in order.
        await ReceivePicture(3, 0, 1, model);
        speaker.Queued.Should().HaveCount(2);
        model.AvatarFrame.Should().Equal(1);
        speaker.Play(1);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(3);

        // What follows sound still playing is not kept back: the face is already in step with it.
        line.Say(new(VoiceCallMessages.BotSaid) { Text = "First answer." });
        line.Play(new byte[4800]);
        await Until(() => speaker.Queued.Count == 3);
    }

    [Fact]
    public async Task A_quiet_face_still_showing_the_last_answer_does_not_start_the_next_ones_voice()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        line.Play(new byte[4800]);
        await Until(() => model.State is CallState.Speaking);
        var speaker = Playback.Output!;
        await ReceivePicture(2, 0, 1, model);
        speaker.Queued.Should().ContainSingle();
        speaker.Play(100);
        line.Say(new(VoiceCallMessages.BotSaid) { Text = "First answer." });
        await Until(() => model.BotWords == "First answer.");
        speaker.Drain();
        await Until(() => model.State is CallState.Listening);

        line.Play(new byte[4800]);
        await Until(() => model.State is CallState.Speaking);
        await ReceivePicture(3, 100, 1, model);
        speaker.Queued.Should().ContainSingle("the picture is of the end of the answer before");
        model.AvatarFrame.Should().Equal(3);

        await ReceivePicture(4, 20, 2, model);
        speaker.Queued.Should().HaveCount(2);
    }

    [Fact]
    public async Task A_face_that_does_not_start_in_time_is_not_waited_for_again_until_it_shows_an_answer()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        line.Play(new byte[4800]);
        await Until(() => model.State is CallState.Speaking);
        var speaker = Playback.Output!;
        speaker.Queued.Should().BeEmpty();

        Time.Advance(CallViewModel.FaceWait);
        await Until(() => speaker.Queued.Count == 1);
        speaker.Play(100);
        line.Say(new(VoiceCallMessages.BotSaid) { Text = "First answer." });
        await Until(() => model.BotWords == "First answer.");
        speaker.Drain();
        await Until(() => model.State is CallState.Listening);

        // The face never said where its pictures belong, so the next answer plays at once.
        await ReceivePicture(2, null, null, model);
        line.Play(new byte[4800]);
        await Until(() => speaker.Queued.Count == 2);
        speaker.Play(100);
        line.Say(new(VoiceCallMessages.BotSaid) { Text = "Second answer." });
        await Until(() => model.BotWords == "Second answer.");
        speaker.Drain();
        await Until(() => model.State is CallState.Listening);

        // Once it has shown a picture of an answer, the voice waits for it again.
        await ReceivePicture(3, 100, 2, model);
        line.Play(new byte[4800]);
        await Until(() => model.State is CallState.Speaking);
        speaker.Queued.Should().HaveCount(2);
        await ReceivePicture(4, 0, 3, model);
        speaker.Queued.Should().HaveCount(3);
    }

    [Fact]
    public async Task A_voice_kept_for_the_face_is_never_played_once_the_person_talks_over_it()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        line.Play(new byte[4800]);
        await Until(() => model.State is CallState.Speaking);
        var speaker = Playback.Output!;

        line.Say(new(VoiceCallMessages.PersonStarted));
        await Until(() => line.FramesSent.Any(frame => frame.Type is VoiceCallMessages.Interrupt));
        line.FramesSent.Single(frame => frame.Type is VoiceCallMessages.Interrupt).HeardMs.Should().Be(0);
        Time.Advance(CallViewModel.FaceWait);
        await ReceivePicture(2, 0, 1, model);
        await ReceivePicture(3, null, null, model);
        model.AvatarFrame.Should().Equal(1);
        speaker.Queued.Should().BeEmpty();
    }

    [Fact]
    public async Task An_answer_whose_voice_is_kept_for_the_face_is_not_over_until_it_has_played()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        line.Play(new byte[4800]);
        line.Say(new(VoiceCallMessages.BotSaid) { Text = "A short answer." });
        await Until(() => model.BotWords == "A short answer.");
        var speaker = Playback.Output!;
        model.State.Should().Be(CallState.Speaking);
        speaker.Queued.Should().BeEmpty();

        await ReceivePicture(2, 0, 1, model);
        speaker.Queued.Should().ContainSingle();
        model.State.Should().Be(CallState.Speaking);
        speaker.Play(100);
        speaker.Drain();
        await Until(() => model.State is CallState.Listening);
    }

    [Fact]
    public async Task A_voice_call_never_waits_for_a_face()
    {
        var model = await Ready();
        line.Play(new byte[4800]);
        await Until(() => Playback.Output!.Queued.Count == 1);
        model.State.Should().Be(CallState.Speaking);
    }

    [Fact]
    public async Task A_timestamped_picture_waits_until_its_audio_has_played()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        line.Play(1, 2, 3, 4);
        await Until(() => Playback.Output!.Queued.Count == 1);
        var speaker = Playback.Output!;
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [1], AvatarAudioMs = 500 });
        line.Say(new(VoiceCallMessages.Failed) { Message = "Picture received." });

        await Until(() => model.Problem == "Picture received.");
        model.AvatarFrame.Should().BeNull();
        speaker.Play(499);
        Time.Advance(TimeSpan.FromMilliseconds(500));
        model.AvatarFrame.Should().BeNull();
        speaker.Play(1);
        Time.Advance(TimeSpan.FromMilliseconds(100));
        await Until(() => model.AvatarFrame is [1]);
    }

    [Fact]
    public async Task A_far_future_picture_does_not_evict_an_imminent_one_and_stale_pictures_expire()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        line.Play(1, 2, 3, 4);
        await Until(() => Playback.Output!.Queued.Count == 1);
        var speaker = Playback.Output!;
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [1], AvatarAudioMs = 900 });
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [2], AvatarAudioMs = 1000 });
        line.Say(new(VoiceCallMessages.Failed) { Message = "Fresh pictures received." });
        await Until(() => model.Problem == "Fresh pictures received.");

        speaker.Play(900);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        await Until(() => model.AvatarFrame is [1]);
        speaker.Play(100);
        Time.Advance(TimeSpan.FromMilliseconds(100));
        await Until(() => model.AvatarFrame is [2]);

        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [3], AvatarAudioMs = 1200 });
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [4], AvatarAudioMs = 2301 });
        line.Say(new(VoiceCallMessages.Failed) { Message = "Window pictures received." });
        await Until(() => model.Problem == "Window pictures received.");
        speaker.Play(200);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(3);
        speaker.Play(1101);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        await Until(() => model.AvatarFrame is [4]);

        await ReceivePicture(5, null, null, model);
        model.AvatarFrame.Should().Equal(4);
        speaker.Drain();
        await ReceivePicture(6, null, null, model);
        model.AvatarFrame.Should().Equal(6);

        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [9], AvatarAudioMs = 3000 });
        line.Say(new(VoiceCallMessages.Failed) { Message = "Expiring picture received." });
        await Until(() => model.Problem == "Expiring picture received.");
        Time.Advance(TimeSpan.FromMilliseconds(1001));
        speaker.Play(699);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(6);
    }

    [Fact]
    public async Task A_picture_for_the_next_answer_waits_for_earlier_queued_audio_to_finish()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        line.Play(new byte[16_000]);
        line.Play(new byte[16_000]);
        line.Play(new byte[16_000]);
        await Until(() => Playback.Output!.Queued.Count == 3);
        var speaker = Playback.Output!;
        line.Say(new(VoiceCallMessages.BotSaid) { Text = "First answer." });
        line.Play(new byte[4800]);
        await Until(() => speaker.Queued.Count == 4);
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [4], AvatarAudioMs = 100 });
        line.Say(new(VoiceCallMessages.Failed) { Message = "Next answer picture received." });
        await Until(() => model.Problem == "Next answer picture received.");

        speaker.Play(1_000);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().BeNull();
        speaker.Play(100);
        Time.Advance(TimeSpan.FromMilliseconds(100));
        await Until(() => model.AvatarFrame is [4]);
    }

    [Fact]
    public async Task Tagged_pictures_use_their_own_answer_base_and_unknown_answers_are_ignored()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        line.Play(new byte[16_000]);
        line.Play(new byte[16_000]);
        line.Play(new byte[16_000]);
        await Until(() => Playback.Output!.Queued.Count == 3);
        var speaker = Playback.Output!;
        line.Say(new(VoiceCallMessages.BotSaid) { Text = "First answer." });
        line.Play(new byte[4800]);
        await Until(() => speaker.Queued.Count == 4);

        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [6], AvatarAudioMs = 900, AvatarAnswer = 1 });
        line.Say(new(VoiceCallMessages.Failed) { Message = "First tagged picture received." });
        await Until(() => model.Problem == "First tagged picture received.");
        speaker.Play(900);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        await Until(() => model.AvatarFrame is [6]);

        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [7], AvatarAudioMs = 100, AvatarAnswer = 4 });
        line.Say(new(VoiceCallMessages.Failed) { Message = "Second tagged picture received." });
        await Until(() => model.Problem == "Second tagged picture received.");
        speaker.Play(100);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(6);
        speaker.Play(100);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        await Until(() => model.AvatarFrame is [7]);

        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [8], AvatarAudioMs = 0, AvatarAnswer = 99 });
        line.Say(new(VoiceCallMessages.Failed) { Message = "Unknown picture received." });
        await Until(() => model.Problem == "Unknown picture received.");
        model.AvatarFrame.Should().Equal(7);
    }

    [Fact]
    public async Task Barge_in_video_recovers_when_the_server_keeps_using_the_straggler_answer()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        line.Play(new byte[4800]);
        await Until(() => Playback.Output!.Queued.Count == 1);
        Playback.Output!.Play(1);
        await ReceivePicture(1, 0, 1, model);
        model.AvatarFrame.Should().Equal(1);

        line.Say(new(VoiceCallMessages.PersonStarted));
        await Until(() => line.FramesSent.Any(frame => frame.Type is VoiceCallMessages.Interrupt));
        line.Play(2, 0);
        line.Say(new(VoiceCallMessages.PersonSaid) { Text = "New question" });
        line.Play(new byte[4800]);
        var speaker = Playback.Output!;

        await ReceivePicture(2, 0, 2, model);
        speaker.Queued.Should().HaveCount(2, "the face is on an answer, whatever the server calls it");
        model.AvatarFrame.Should().Equal(1);
        Time.Advance(TimeSpan.FromMilliseconds(600));
        speaker.Play(40);
        await ReceivePicture(3, 40, 2, model);
        model.AvatarFrame.Should().Equal(1);

        Time.Advance(TimeSpan.FromMilliseconds(500));
        speaker.Play(30);
        await ReceivePicture(4, 80, 2, model);
        model.AvatarFrame.Should().Equal(1);
        speaker.Play(10);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(4);

        await ReceivePicture(5, 90, 2, model);
        model.AvatarFrame.Should().Equal(4);
        speaker.Play(10);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(5);
    }

    [Fact]
    public async Task Dropped_answer_pictures_do_not_postpone_the_stall_fallback()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        line.Play(new byte[4800]);
        await Until(() => Playback.Output!.Queued.Count == 1);
        Playback.Output!.Play(1);
        await ReceivePicture(1, 0, 1, model);

        for (var answer = 2; answer <= 4; answer++)
        {
            Time.Advance(TimeSpan.FromSeconds(1));
            await ReceivePicture((byte)answer, 0, answer, model);
            model.AvatarFrame.Should().Equal(1);
        }

        Time.Advance(TimeSpan.FromSeconds(1));
        model.AvatarFrame.Should().BeNull();
        model.AvatarNote.Should().Be(VoiceWords.AvatarUnavailable);
        model.VideoOn.Should().BeTrue();
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task A_stall_or_sustained_lead_never_presents_future_speech(bool playbackAdvances)
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        line.Play(new byte[48_000]);
        line.Play(new byte[48_000]);
        await Until(() => Playback.Output!.Queued.Count == 2);
        var speaker = Playback.Output!;
        for (var index = 1; index <= 3; index++)
        {
            if (index > 1)
            {
                Time.Advance(TimeSpan.FromMilliseconds(250));
                if (playbackAdvances)
                {
                    speaker.Play(250);
                }
            }

            var offset = playbackAdvances ? speaker.PlayedMilliseconds + 1500 : index * 100;
            await ReceivePicture((byte)index, offset, 1, model);
            model.AvatarFrame.Should().BeNull();
        }

        speaker.Play(playbackAdvances ? 1250 : 200);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(2);
        speaker.Play(playbackAdvances ? 250 : 100);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(3);
    }

    [Fact]
    public async Task Untimed_video_cannot_erase_a_waiting_speech_frame_or_jump_ahead_of_it()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        line.Play(new byte[4800]);
        await ReceivePicture(2, 50, 1, model);
        await ReceivePicture(3, null, null, model);
        model.AvatarFrame.Should().Equal(1);
        Playback.Output!.Play(50);
        Time.Advance(TimeSpan.FromMilliseconds(25));
        model.AvatarFrame.Should().Equal(2);
    }

    [Fact]
    public async Task A_late_picture_cannot_rewind_or_replace_newer_due_speech()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        line.Play(new byte[4800]);
        await ReceivePicture(1, 75, 1, model);
        Playback.Output!.Play(80);
        await ReceivePicture(2, 50, 1, model);
        model.AvatarFrame.Should().Equal(1);
        await ReceivePicture(3, 60, 1, model);
        model.AvatarFrame.Should().Equal(1);
    }

    [Fact]
    public async Task Future_pictures_cannot_hide_a_stalled_output_and_video_recovers_when_audio_advances()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        line.Play(new byte[48_000]);
        for (var index = 1; index <= 4; index++)
        {
            await ReceivePicture((byte)(index + 1), index * 100, 1, model);
            Time.Advance(TimeSpan.FromSeconds(1));
        }

        model.AvatarFrame.Should().BeNull();
        model.AvatarNote.Should().Be(VoiceWords.AvatarUnavailable);
        model.VideoOn.Should().BeTrue();
        Playback.Output!.Play(500);
        await ReceivePicture(6, 500, 1, model);
        model.AvatarFrame.Should().Equal(6);
        model.AvatarNote.Should().BeNull();
    }

    [Fact]
    public async Task A_missing_speech_signal_releases_the_voice_but_waits_for_output_before_moving()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        line.Play(new byte[4800]);
        await Until(() => model.State is CallState.Speaking);
        Time.Advance(CallViewModel.FaceWait);
        var speaker = Playback.Output!;
        speaker.Queued.Should().ContainSingle();
        await ReceivePicture(2, null, null, model);
        model.AvatarFrame.Should().Equal(1);
        speaker.Play(30);
        await ReceivePicture(3, null, null, model);
        model.AvatarFrame.Should().Equal(1);
        await ReceivePicture(4, 30, 1, model);
        model.AvatarFrame.Should().Equal(4);
    }

    [Fact]
    public async Task Ten_answers_wait_for_output_start_and_follow_the_playback_clock()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready));
        await ReceivePicture(1, null, null, model);
        var speaker = Playback.Output!;
        for (var turn = 1; turn <= 10; turn++)
        {
            var previous = model.AvatarFrame;
            line.Play(new byte[48_000]);
            await ReceivePicture(2, 0, turn, model);
            speaker.Queued.Should().HaveCount(turn);
            Time.Advance(TimeSpan.FromMilliseconds(30 * turn));
            model.AvatarFrame.Should().BeSameAs(previous);
            speaker.Play(25);
            Time.Advance(TimeSpan.FromMilliseconds(25));
            model.AvatarFrame.Should().Equal(2);
            for (var frame = 1; frame <= 14; frame++)
            {
                var due = frame * 1000 / 15;
                await ReceivePicture((byte)(frame + 2), due, turn, model);
                speaker.Play(due - 1 - speaker.PlayedMilliseconds % 1000);
                Time.Advance(TimeSpan.FromMilliseconds(25));
                model.AvatarFrame.Should().Equal((byte)(frame + 1));
                speaker.Play(1);
                Time.Advance(TimeSpan.FromMilliseconds(25));
                model.AvatarFrame.Should().Equal((byte)(frame + 2));
            }

            speaker.Play(1000 - speaker.PlayedMilliseconds % 1000);
            line.Say(new(VoiceCallMessages.BotSaid) { Text = $"Answer {turn}" });
            await Until(() => model.BotWords == $"Answer {turn}");
            speaker.Drain();
            await Until(() => model.State is CallState.Listening);
        }
    }

    [Fact]
    public async Task A_soft_avatar_stall_keeps_video_on_and_the_next_picture_recovers()
    {
        var model = await Connected(facedBot, video: true);
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [1] });
        await Until(() => model.AvatarFrame is [1]);

        line.Say(new(VoiceCallMessages.AvatarStalled));
        await Until(() => model.AvatarNote is not null);
        model.AvatarFrame.Should().BeNull();
        model.AvatarNote.Should().Be(VoiceWords.AvatarUnavailable);
        model.VideoOn.Should().BeTrue();
        model.Problem.Should().BeNull();

        line.Play(new byte[4800]);
        await Until(() => model.State is CallState.Speaking);
        Playback.Output!.Queued.Should().ContainSingle();
        await ReceivePicture(2, null, null, model);
        model.AvatarFrame.Should().BeNull();
        Playback.Output.Play(20);
        await ReceivePicture(3, 20, 1, model);
        model.AvatarFrame.Should().Equal(3);
        model.AvatarNote.Should().BeNull();
    }

    [Fact]
    public async Task Each_state_has_its_word_and_is_announced_once()
    {
        var model = await Connected();
        model.State.Should().Be(CallState.Connecting);
        model.StateWord.Should().Be("Connecting");
        connectedTo!.Scheme.Should().Be("wss");
        connectedTo.AbsolutePath.Should().Be(callPath);

        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        await Until(() => model.State is CallState.Listening);
        model.Elapsed.Should().Be("0:00");
        Time.Advance(TimeSpan.FromSeconds(65));
        model.Elapsed.Should().Be("1:05");

        line.Say(new(VoiceCallMessages.PersonStarted));
        line.Say(new(VoiceCallMessages.PersonSaid) { Text = "Sample question" });
        await Until(() => model.State is CallState.Thinking);
        model.PersonWords.Should().Be("Sample question");

        line.Say(new(VoiceCallMessages.BotSaying) { Text = "Sample " });
        line.Play(1, 2, 3, 4);
        line.Say(new(VoiceCallMessages.BotSaying) { Text = "answer" });
        await Until(() => model.BotWords == "Sample answer");
        model.State.Should().Be(CallState.Speaking);
        Playback.Output!.Queued.Should().ContainSingle();

        line.Say(new(VoiceCallMessages.BotSaid) { Text = "Sample answer." });
        await Until(() => model.BotWords == "Sample answer.");
        model.State.Should().Be(CallState.Speaking, "its voice is still playing");

        Playback.Output.Drain();
        model.State.Should().Be(CallState.Listening);

        model.ToggleMute();
        model.State.Should().Be(CallState.Muted);
        model.StateWord.Should().Be("Muted");
        model.MuteLabel.Should().Be("Unmute");
        model.ToggleMute();

        await model.HangUp();
        model.State.Should().Be(CallState.Ended);
        model.StateWord.Should().Be("Call ended");
        model.Problem.Should().BeNull();
        line.FramesSent.Select(frame => frame.Type).Should().Equal(VoiceCallMessages.Hangup);
        Capture.Listening.Should().BeFalse();
        Playback.Output.Disposed.Should().BeTrue();

        // The clock moving on is not a change of state: each word was said once, when the state changed to it.
        announced.Should().Equal("Connecting", "Listening", "Thinking", "Speaking", "Listening", "Muted", "Listening", "Call ended");
    }

    [Fact]
    public async Task Talking_over_the_bot_stops_its_voice_at_once_and_says_how_much_was_heard()
    {
        var model = await Ready();
        Playback.Output!.Play(5000);
        line.Play(1, 2);
        line.Say(new(VoiceCallMessages.BotSaying) { Text = "A long sample answer" });
        await Until(() => model.State is CallState.Speaking);
        Playback.Output.Play(1240);
        var before = Time.GetUtcNow();

        line.Say(new(VoiceCallMessages.PersonStarted));
        await Until(() => line.FramesSent.Count == 1);

        Playback.Output.Flushes.Should().Be(1);
        (Time.GetUtcNow() - before).Should().BeLessThan(TimeSpan.FromMilliseconds(200), "no clock time passes before the voice stops");
        line.FramesSent.Single().Should().BeEquivalentTo(new VoiceCallFrame(VoiceCallMessages.Interrupt) { HeardMs = 1240 });
        model.State.Should().Be(CallState.Listening);

        // What is left of the answer that was cut off is not played.
        line.Play(3, 4);
        line.Say(new(VoiceCallMessages.BotSaid) { Text = "A long sample" });
        line.Say(new(VoiceCallMessages.PersonSaid) { Text = "Sample interruption" });
        await Until(() => model.State is CallState.Thinking);
        Playback.Output.Queued.Should().ContainSingle();

        // The next answer plays, and is measured from its own start.
        line.Play(5, 6);
        await Until(() => Playback.Output.Queued.Count == 2);
        Playback.Output.Play(300);
        line.Say(new(VoiceCallMessages.PersonStarted));
        await Until(() => line.FramesSent.Count == 2);
        line.FramesSent[1].HeardMs.Should().Be(300);
    }

    [Fact]
    public async Task The_person_starting_to_speak_while_the_bot_is_silent_interrupts_nothing()
    {
        var model = await Ready();

        line.Say(new(VoiceCallMessages.PersonStarted));
        line.Say(new(VoiceCallMessages.PersonSaid) { Text = "Sample words" });
        await Until(() => model.State is CallState.Thinking);

        line.FramesSent.Should().BeEmpty();
        Playback.Output!.Flushes.Should().Be(0);
    }

    [Fact]
    public async Task What_the_microphone_hears_is_sent_and_mute_sends_nothing()
    {
        var model = await Ready();

        Capture.Hear(1, 2);
        await Until(() => line.AudioSent.Count == 1);
        line.AudioSent.Single().Should().Equal(1, 2);

        model.ToggleMute();
        Capture.Hear(3, 4);
        model.ToggleMute();
        Capture.Hear(5, 6);
        await Until(() => line.AudioSent.Count == 2);

        line.AudioSent.Select(sent => sent[0]).Should().Equal(1, 5);
    }

    [Fact]
    public async Task Where_the_device_cancels_no_echo_the_microphone_is_ignored_for_a_moment_after_the_bot_starts()
    {
        Capture.CancelsEcho = false;
        var model = await Ready();
        Capture.Hear(1);
        await Until(() => line.AudioSent.Count == 1);

        line.Play(9, 9);
        await Until(() => model.State is CallState.Speaking);
        Capture.Hear(2);
        Time.Advance(TimeSpan.FromMilliseconds(599));
        Capture.Hear(3);
        Time.Advance(TimeSpan.FromMilliseconds(1));
        Capture.Hear(4);
        await Until(() => line.AudioSent.Count == 2);

        line.AudioSent.Select(sent => sent[0]).Should().Equal(1, 4);

        // A piece that follows while the voice is already playing starts no new guard.
        line.Play(9, 9);
        await Until(() => Playback.Output!.Queued.Count == 2);
        Capture.Hear(5);
        await Until(() => line.AudioSent.Count == 3);
    }

    [Fact]
    public async Task The_bots_voice_plays_through_the_devices_output_for_a_call()
    {
        await Ready();

        // Played any other way, a phone does not take the voice out of its microphone and the bot answers itself.
        Playback.Output!.ForCall.Should().BeTrue();
        Playback.Output.SampleRate.Should().Be(PcmAudio.SampleRate);
    }

    [Fact]
    public async Task Where_the_device_cancels_echo_the_microphone_is_never_ignored()
    {
        var model = await Ready();

        line.Play(9, 9);
        await Until(() => model.State is CallState.Speaking);
        Capture.Hear(2);

        await Until(() => line.AudioSent.Count == 1);
    }

    [Theory]
    [InlineData(AudioCaptureFailure.PermissionRefused, "DroverHand is not allowed to use the microphone. Allow it for this site in the browser's site settings, then try again.")]
    [InlineData(AudioCaptureFailure.NoMicrophone, "This device has no microphone DroverHand can use. Connect one and try again.")]
    public async Task A_microphone_that_cannot_be_used_ends_the_call_before_it_starts(AudioCaptureFailure failure, string sentence)
    {
        Capture.Refuses = failure;
        var model = await Connected();
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        await Until(() => model.State is CallState.NotStarted);

        model.State.Should().Be(CallState.NotStarted);
        model.Problem.Should().Be(sentence);
        model.NeedsModel.Should().BeFalse();
        line.State.Should().Be(WebSocketState.Closed, "the call is let go");
    }

    [Theory]
    [InlineData(VoiceCallEndReasons.TimeLimit, 30, "The call reached this server's limit of 30 minutes. Call again to go on.")]
    [InlineData(VoiceCallEndReasons.Provider, null, "The speech provider ended the call. Call again to go on.")]
    [InlineData(VoiceCallEndReasons.Server, null, "The call was disconnected. Call again to go on.")]
    public async Task A_call_the_server_ends_says_why(string reason, int? maxMinutes, string sentence)
    {
        var model = await Connected();
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice", MaxMinutes = maxMinutes });
        await Until(() => model.State is CallState.Listening);

        line.Say(new(VoiceCallMessages.Ended) { Reason = reason });
        await Until(() => model.State is CallState.Ended);

        model.Problem.Should().Be(sentence);
        Capture.Listening.Should().BeFalse();
    }

    [Fact]
    public async Task A_failure_during_the_call_is_shown_and_the_call_goes_on()
    {
        var model = await Ready();

        line.Say(new(VoiceCallMessages.Failed) { Message = "The sample provider dropped a reply." });
        await Until(() => model.Problem is not null);

        model.Problem.Should().Be("The sample provider dropped a reply.");
        model.InCall.Should().BeTrue();
    }

    [Fact]
    public async Task A_failure_banner_clears_once_the_call_carries_on()
    {
        var model = await Ready();

        line.Say(new(VoiceCallMessages.Failed) { Message = "The provider refused part of the call." });
        await Until(() => model.Problem is not null);

        line.Say(new(VoiceCallMessages.PersonSaid) { Text = "Can you hear me?" });
        await Until(() => model.Problem is null);
        model.State.Should().Be(CallState.Thinking);

        line.Say(new(VoiceCallMessages.Failed) { Message = "The provider refused part of the call." });
        await Until(() => model.Problem is not null);

        line.Say(new(VoiceCallMessages.BotSaying) { Text = "Yes." });
        await Until(() => model.Problem is null);
        model.State.Should().Be(CallState.Speaking);
    }

    [Fact]
    public async Task A_dropped_connection_ends_the_call()
    {
        var model = await Ready();

        line.Drop();
        await Until(() => model.State is CallState.Ended);

        model.Problem.Should().Be("The call was disconnected. Call again to go on.");
    }

    [Fact]
    public async Task Hanging_up_while_the_microphone_is_still_being_asked_for_lets_everything_go()
    {
        Capture.Asking = new(TaskCreationOptions.RunContinuationsAsynchronously);
        Offer(live: Filled("sample-realtime"));
        Server.Answer("GET", callPath, HttpStatusCode.UpgradeRequired);
        var model = await Opened();
        await model.Start(bot, threadId);
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        await Until(() => Capture.ListeningStarted == 1);
        model.State.Should().Be(CallState.Connecting);

        await model.HangUp();

        model.Active.Should().BeFalse("a call that was never connected leaves nothing to show");
        line.State.Should().Be(WebSocketState.Closed);
        Playback.Output!.Disposed.Should().BeTrue();

        // The person answers the device's question after all: the microphone it hands over is let go at once.
        Capture.Asking.SetResult();
        await Until(() => Capture.ListeningStopped == 1);
        Capture.Listening.Should().BeFalse();
        model.Active.Should().BeFalse();
    }

    [Fact]
    public async Task The_words_are_hidden_until_asked_for_and_the_surface_shrinks_to_a_bar()
    {
        var model = await Ready();

        model.WordsShown.Should().BeFalse();
        model.WordsLabel.Should().Be("Show words");
        model.ToggleWords();
        model.WordsShown.Should().BeTrue();
        model.WordsLabel.Should().Be("Hide words");

        model.Shrunk.Should().BeFalse();
        model.ToggleShrunk();
        model.Shrunk.Should().BeTrue();
        model.ShrinkLabel.Should().Be("Expand the call");

        // Pressing Call again during a call brings the surface back; it starts no second call.
        await model.Start(bot, threadId);
        model.Shrunk.Should().BeFalse();
        Server.Requests.Count(request => request.Path == callPath).Should().Be(1);
    }

    [Fact]
    public async Task Steady_audio_and_transcript_streaming_emit_targeted_notifications_instead_of_full_refreshes()
    {
        var model = await Ready();
        line.Play(new byte[960]);
        await Until(() => model.State is CallState.Speaking);

        List<string?> notifications = [];
        model.PropertyChanged += (_, change) => notifications.Add(change.PropertyName);

        for (var chunk = 0; chunk < 100; chunk++)
        {
            line.Play(new byte[960]);
        }

        await Until(() => Playback.Output!.Queued.Count == 101);
        notifications.Should().BeEmpty("steady-state audio chunks must not trigger full UI refreshes");

        for (var token = 0; token < 20; token++)
        {
            line.Say(new(VoiceCallMessages.BotSaying) { Text = "word " });
        }

        await Until(() => model.BotWords.Length >= 100);
        notifications.Should().NotContain(string.Empty, "streaming transcript deltas update BotWords without full refreshes");
        notifications.Should().OnlyContain(name => name == nameof(CallViewModel.BotWords));
    }

    #endregion

    #region Private Methods

    private async Task<CallViewModel> Opened(bool showsVideo = true, bool narrowVideo = false)
    {
        var connection = new CallConnection(Connect, () => showsVideo, () => narrowVideo);
        var model = new CallViewModel(
            Voice, Api, Session, Capture, Playback, connection, Ui, Time, NullLogger<CallViewModel>.Instance);
        var last = string.Empty;
        model.PropertyChanged += (_, _) =>
        {
            if (model.StateWord != last)
            {
                last = model.StateWord;
                if (last.Length > 0)
                {
                    announced.Add(last);
                }
            }
        };
        await model.Open();
        return model;
    }

    // The server would take the call, and the socket is the scripted one.
    private async Task<CallViewModel> Connected(
        BotSummary? called = null,
        bool video = false,
        bool narrowVideo = false)
    {
        Offer(listen: Filled("sample-whisper"), speak: Filled("sample-tts"), live: Filled("sample-realtime"));
        Server.Answer("GET", callPath, HttpStatusCode.UpgradeRequired);
        var model = await Opened(narrowVideo: narrowVideo);
        await model.Start(called ?? bot, threadId, video);
        return model;
    }

    private async Task<CallViewModel> Ready(BotSummary? called = null)
    {
        var model = await Connected(called);
        line.Say(new(VoiceCallMessages.Ready) { Model = "sample-realtime", Voice = "sample-voice" });
        await Until(() => model.State is CallState.Listening);
        return model;
    }

    private Task<WebSocket> Connect(Uri address, CancellationToken cancellationToken)
    {
        connectedTo = address;
        return Task.FromResult<WebSocket>(line);
    }

    private async Task ReceivePicture(byte jpeg, int? audioMs, long? answer, CallViewModel model)
    {
        line.Say(new(VoiceCallMessages.AvatarFrame) { Jpeg = [jpeg], AvatarAudioMs = audioMs, AvatarAnswer = answer });
        var received = $"Picture {jpeg} received.";
        line.Say(new(VoiceCallMessages.Failed) { Message = received });
        await Until(() => model.Problem == received);
    }

    private static async Task Until(Func<bool> condition)
    {
        for (var tries = 0; tries < 300 && !condition(); tries++)
        {
            await Task.Delay(TimeSpan.FromMilliseconds(10), TestContext.Current.CancellationToken);
        }

        condition().Should().BeTrue("the condition should hold once the call has taken it in");
    }

    #endregion
}
