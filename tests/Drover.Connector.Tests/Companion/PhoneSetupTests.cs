namespace Drover.Connector.Tests.Companion;

/// <summary>The person's switches as the phone keeps them. Every value below is a sample.</summary>
public sealed class PhoneSettingsTests : IDisposable
{
    #region Private Fields

    private readonly TempFolder temp = new();

    private readonly RecordingLogger log = new();

    #endregion

    #region Public Methods

    public void Dispose() => temp.Dispose();

    #endregion

    #region Tests

    [Fact]
    public void With_no_file_each_switch_is_the_careful_one()
    {
        var settings = new PhoneSettings(Path.Combine(temp.Path, "none", "switches.json"), log);

        settings.Read().Should().Be(new PhoneSwitches(AllowEveryApp: false, AllowGuardedApps: false, PauseOnTouch: true));
    }

    [Fact]
    public void A_switch_the_person_turned_is_kept()
    {
        var file = Path.Combine(temp.Path, "kept", "switches.json");

        new PhoneSettings(file, log).Write(new PhoneSwitches(true, true, false)).Should().BeTrue();

        new PhoneSettings(file, log).Read().Should().Be(new PhoneSwitches(true, true, false));
    }

    [Theory]
    [InlineData("not json")]
    [InlineData("null")]
    [InlineData("[]")]
    [InlineData("{\"allowEveryApp\":\"yes\"}")]
    public void A_file_that_cannot_be_read_loosens_nothing(string content)
    {
        var file = Path.Combine(temp.Path, "switches.json");
        File.WriteAllText(file, content);

        new PhoneSettings(file, log).Read().Should().Be(new PhoneSwitches());
    }

    [Fact]
    public void A_switch_the_file_does_not_name_is_the_careful_one()
    {
        var file = Path.Combine(temp.Path, "switches.json");
        File.WriteAllText(file, "{\"allowEveryApp\":true}");

        new PhoneSettings(file, log).Read().Should().Be(new PhoneSwitches(AllowEveryApp: true, AllowGuardedApps: false, PauseOnTouch: true));
    }

    [Fact]
    public void The_two_switches_reach_the_screen_jobs_as_choices_and_the_file_keeps_only_the_switches()
    {
        var file = Path.Combine(temp.Path, "switches.json");

        var phone = ScreenChoices.Safe with { AskOnceForTheScreen = true };
        new PhoneSwitches().Choices.Should().Be(phone, "a phone asks once per conversation before a bot takes it over");
        new PhoneSwitches(AllowEveryApp: true).Choices.Should().Be(phone with { AskForEachApp = false }, "full auto asks nothing");
        new PhoneSwitches(AllowGuardedApps: true).Choices.Should().Be(phone with { RefuseApps = false });
        new PhoneSwitches(true, true, false).Choices.Should().Be(
            new ScreenChoices(AskForEachApp: false, RefuseApps: false, RefuseKeys: true, RefuseText: true, AskOnceForTheScreen: true),
            "a phone has no switch for the refused keys or text, and the touch switch is not one of the choices");

        new PhoneSettings(file, log).Write(new PhoneSwitches(true, true, false)).Should().BeTrue();
        using var kept = JsonDocument.Parse(File.ReadAllText(file));
        kept.RootElement.EnumerateObject().Select(property => property.Name).Should().Equal("allowEveryApp", "allowGuardedApps", "pauseOnTouch");
    }

    #endregion
}


public sealed class PairingTextTests
{
    #region Tests

    [Theory]
    [InlineData("drover-connector https://drover.example ABCD-EFGH-JKLM", "https://drover.example", "ABCD-EFGH-JKLM")]
    [InlineData("  drover-connector\nhttps://drover.example:8443\tabcd-efgh-jk12 \n", "https://drover.example:8443", "ABCD-EFGH-JK12")]
    [InlineData("ABCD-EFGH-JKLM", null, "ABCD-EFGH-JKLM")]
    [InlineData("https://drover.example", "https://drover.example", null)]
    [InlineData("drover-connector", null, null)]
    [InlineData("ABCD-EFGH ABCDEFGHJKLM ABCD-EFGH-JKLM-NOPQ AB!D-EFGH-JKLM", null, null)]
    [InlineData("", null, null)]
    [InlineData(null, null, null)]
    public void The_command_or_its_two_parts_are_found(string? pasted, string? address, string? code) =>
        PairingText.Find(pasted).Should().Be(new PairingRead(address, code));

    [Fact]
    public void Only_a_secure_address_and_a_code_of_the_right_shape_pair()
    {
        PairingText.Check("https://drover.example/some/page", " abcd-efgh-jklm ")
            .Should().Be((new Uri("https://drover.example"), "ABCD-EFGH-JKLM", null));
        PairingText.Check("", "ABCD-EFGH-JKLM").Refusal.Should().Be(PairingText.NoAddressSentence);
        PairingText.Check("https://drover.example", "").Refusal.Should().Be(PairingText.NoCodeSentence);
        PairingText.Check("https://drover.example", "ABCD").Refusal.Should().Be(PairingText.NoCodeSentence);
        PairingText.Check("http://drover.example", "ABCD-EFGH-JKLM").Refusal.Should().Be(ConnectorHttp.NotSecureSentence);
        PairingText.Check("https://sam:sample@drover.example", "ABCD-EFGH-JKLM").Origin.Should().BeNull("an address never carries a name and password");
        PairingText.Check("drover.example", "ABCD-EFGH-JKLM").Origin.Should().BeNull();
    }

    #endregion
}


public sealed class PhoneGuideTests
{
    #region Tests

    [Fact]
    public void The_screen_is_offered_only_when_every_step_is_done()
    {
        PhoneGuide.Offers(new PhoneReadiness(true, true, true, true)).Should().BeTrue();
        PhoneGuide.Offers(new PhoneReadiness(false, true, true, true)).Should().BeFalse("it is not paired");
        PhoneGuide.Offers(new PhoneReadiness(true, false, true, true)).Should().BeFalse("Stop lives in a notification");
        PhoneGuide.Offers(new PhoneReadiness(true, true, false, true)).Should().BeFalse("the service is off");
    }

    [Fact]
    public void Each_step_says_what_to_do_and_has_one_button()
    {
        var lines = PhoneGuide.Lines(new PhoneReadiness(true, false, false, true));

        lines.Select(line => line.Step).Should().Equal(PhoneStep.Pair, PhoneStep.Notifications, PhoneStep.RestrictedSettings, PhoneStep.Accessibility);
        lines.Select(line => line.Done).Should().Equal(true, false, false, false);
        lines.Should().OnlyContain(line => line.Title.Length > 0 && line.What.EndsWith('.') && line.Button.Length > 0);
        lines[2].What.Should().Contain("Allow restricted settings");
        lines[3].Button.Should().Be("Open Accessibility");
    }

    [Fact]
    public void The_hidden_switch_step_is_shown_only_where_android_hides_it_and_is_done_with_the_service()
    {
        PhoneGuide.Lines(new PhoneReadiness(true, true, false, false)).Select(line => line.Step)
            .Should().Equal(PhoneStep.Pair, PhoneStep.Notifications, PhoneStep.Accessibility);
        PhoneGuide.Lines(new PhoneReadiness(true, true, true, true)).Should().OnlyContain(line => line.Done);
    }

    [Fact]
    public void The_notification_says_who_uses_what_and_when_it_is_paused()
    {
        PhoneGuide.StatusWords(new ScreenStatus(false, false, null)).Should().Be("Bots you allow can use this screen.");
        PhoneGuide.StatusWords(new ScreenStatus(true, false, "Mail (sample)", "Atlas (sample)")).Should().Be("Atlas (sample) is using Mail (sample).");
        PhoneGuide.StatusWords(new ScreenStatus(true, false, null, null)).Should().Be("A bot is using this screen.");
        PhoneGuide.StatusWords(new ScreenStatus(true, true, "Mail (sample)", "Atlas (sample)")).Should().Be("Paused. No bot can use this screen.");
    }

    [Fact]
    public void The_pairing_question_names_the_account_the_space_and_the_server_as_text_only()
    {
        var paired = new ConnectorCredential(new Uri("https://drover.example"), "sample-token", Guid.NewGuid(), "Sample phone", "Sam\n(sample)", "Home ‮(sample)");

        PhoneGuide.PairQuestion(paired).Should().Be("Pair this phone with Sam (sample)'s account in Home (sample) on drover.example?");
        PhoneGuide.PairQuestion(paired).Should().NotContain("sample-token");
    }

    [Fact]
    public void Android_shows_the_same_description_of_the_service_as_the_companion_does()
    {
        var words = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "Companion", "strings.xml")).Root!.Elements("string")
            .Single(word => (string?)word.Attribute("name") == "screen_service_description").Value;

        words.Should().Be(PhoneGuide.ServiceDescription);
    }

    #endregion
}
