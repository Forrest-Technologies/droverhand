namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class ChatPreferenceTests
{
    #region Preferences

    [Fact]
    public void Fresh_and_unrecognized_settings_keep_the_theme_and_current_behaviors()
    {
        var device = new MemorySettings();
        AssertDefaults(Open(device));
        device.Write("drover.conversation.busy-send", "1");
        device.Write("drover.conversation.layout", "1");
        device.Write("drover.conversation.width", "Wide, Full");
        device.Write("drover.conversation.reply-scroll", "Unknown");
        device.Write("drover.conversation.send-shortcut", "-1");
        device.Write("drover.conversation.message-times", "2");
        AssertDefaults(Open(device));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void A_change_applies_once_even_when_storage_is_unavailable(bool refuses)
    {
        var device = new MemorySettings { Refuses = refuses };
        var settings = Open(device);
        List<string?> changes = [];
        settings.PropertyChanged += (_, args) => changes.Add(args.PropertyName);
        Choose(settings);
        Choose(settings);

        changes.Should().Equal(nameof(settings.Layout), nameof(settings.Width), nameof(settings.Scrolling),
            nameof(settings.SendShortcut), nameof(settings.WhileWorking), nameof(settings.MessageTimes));
        AssertChoices(settings);
        if (refuses)
        {
            device.Values.Should().BeEmpty();
            AssertDefaults(Open(device));
        }
        else
        {
            AssertChoices(Open(device));
        }
    }

    [Fact]
    public void Switching_back_to_the_theme_retains_the_other_choices()
    {
        var device = new MemorySettings();
        var settings = Open(device);
        Choose(settings);
        settings.Layout = ChatLayout.Bubbles;
        settings.StyleFor(ConversationStyle.Document).Should().Be(ConversationStyle.Bubbles);
        settings.Layout = ChatLayout.Theme;

        var saved = Open(device);
        saved.StyleFor(ConversationStyle.Document).Should().Be(ConversationStyle.Document);
        saved.StyleFor(ConversationStyle.Bubbles).Should().Be(ConversationStyle.Bubbles);
        saved.Width.Should().Be(ChatWidth.Full);
        saved.SendShortcut.Should().Be(SendShortcut.ModifiedEnter);
    }

    #endregion

    #region Private Methods

    private static ConversationDisplaySettings Open(MemorySettings device) =>
        new(device, NullLogger<ConversationDisplaySettings>.Instance);

    private static void Choose(ConversationDisplaySettings settings)
    {
        settings.Layout = ChatLayout.Document;
        settings.Width = ChatWidth.Full;
        settings.Scrolling = ReplyScroll.FollowLatest;
        settings.SendShortcut = SendShortcut.ModifiedEnter;
        settings.WhileWorking = BusySend.Steer;
        settings.MessageTimes = MessageTimeFormat.Relative;
    }

    private static void AssertChoices(ConversationDisplaySettings settings)
    {
        settings.StyleFor(ConversationStyle.Bubbles).Should().Be(ConversationStyle.Document);
        settings.Width.Should().Be(ChatWidth.Full);
        settings.Scrolling.Should().Be(ReplyScroll.FollowLatest);
        settings.SendShortcut.Should().Be(SendShortcut.ModifiedEnter);
        settings.WhileWorking.Should().Be(BusySend.Steer);
        settings.MessageTimes.Should().Be(MessageTimeFormat.Relative);
        settings.ShowStatusBar.Should().BeTrue();
    }

    private static void AssertDefaults(ConversationDisplaySettings settings)
    {
        settings.Layout.Should().Be(ChatLayout.Theme);
        settings.Width.Should().Be(ChatWidth.Standard);
        settings.Scrolling.Should().Be(ReplyScroll.PauseAtStart);
        settings.SendShortcut.Should().Be(SendShortcut.Enter);
        settings.WhileWorking.Should().Be(BusySend.Queue);
        settings.MessageTimes.Should().Be(MessageTimeFormat.TwelveHour);
        settings.ShowStatusBar.Should().BeTrue();
    }

    #endregion
}
