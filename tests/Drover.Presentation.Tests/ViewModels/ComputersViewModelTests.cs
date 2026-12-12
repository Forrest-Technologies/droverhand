namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The Computers screen against a fake server: empty, loading, failed with retry, pairing with the command built from
/// the signed-in origin and both sentences, code expiry, connected and last-seen wording, routines and shared
/// conversation allowances, removal, and accessible names. On a desktop, this computer's screen: every state with
/// its sentence, the two switches, Pause and Resume, the apps bots may always use, and the question for an app with
/// its three answers. Which bots may use each computer, and the sheet that chooses them. Every computer, folder, code, bot and app here is a sample.
/// </summary>
public sealed class ComputersViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string connectors = $"/api/spaces/{SpaceId}/connectors";

    private static readonly Guid laptopId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c1");

    private static readonly Guid desktopId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c2");

    private static readonly Guid workstationId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c3");

    private static readonly Guid studioId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c4");

    private static readonly string bots = $"/api/spaces/{SpaceId}/bots";

    private static readonly Guid writerId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000b1");

    private static readonly Guid helperId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000b2");

    private static readonly DateTimeOffset now = new(2026, 12, 8, 14, 0, 0, TimeSpan.Zero);

    private readonly FakeTimeProvider time = new(now);

    #endregion

    #region Constructors

    public ComputersViewModelTests()
    {
        SignedIn();
        Server.Answer("GET", connectors, Array.Empty<ConnectorSummary>());
        Server.Answer(
            "POST",
            $"{connectors}/pairing",
            new ConnectorPairingResponse(laptopId, "ABCD-EFGH-JKLM", now.AddMinutes(10)),
            HttpStatusCode.Created);
    }

    #endregion

    #region Public Methods

    [Fact]
    public async Task Empty_state_says_its_sentence()
    {
        var model = Model();

        await model.Open();

        model.State.Should().Be(ProjectScreenState.Ready);
        model.IsEmpty.Should().BeTrue();
        model.Computers.Should().BeEmpty();
        ComputersViewModel.Job.Should().Be("See which of your computers a bot can work on, and add or remove one.");
        ComputersViewModel.EmptySentence.Should().Be("No computers yet. Add one to let a bot work in a folder on it.");
        ComputersViewModel.AddComputerWords.Should().Be("Add a computer");
    }

    [Fact]
    public async Task Loading_and_failed_say_theirs_and_try_again_reloads()
    {
        var gate = Server.Hold("GET", connectors);
        var model = Model();

        var opening = model.Open();

        model.State.Should().Be(ProjectScreenState.Loading);
        ComputersViewModel.LoadingWords.Should().Be("Loading your computers.");

        Server.Refuse("GET", connectors, HttpStatusCode.InternalServerError, "The database is starting.");
        gate.SetResult();
        await opening;

        model.State.Should().Be(ProjectScreenState.Failed);
        ComputersViewModel.LoadFailedSentence.Should().Be("Drover could not load your computers.");
        ComputersViewModel.TryAgainWords.Should().Be("Try again");
        model.LoadProblem.Should().Be("The server could not answer. Try again. If it keeps happening, check the server log.");

        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sam's laptop", connected: true)]);
        await model.Load();

        model.State.Should().Be(ProjectScreenState.Ready);
        model.LoadProblem.Should().BeNull();
        model.Computers.Should().ContainSingle().Which.Name.Should().Be("Sam's laptop");
    }

    [Fact]
    public async Task A_computer_that_offers_its_screen_says_so_and_where_a_bot_is_given_its_tools()
    {
        Server.Answer(
            "GET",
            connectors,
            (ConnectorSummary[])
            [
                SampleComputer(laptopId, "Sample phone", connected: true, folders: [], platform: "android", screen: new(1080, 2400, "android")),
                SampleComputer(desktopId, "Sample tablet", connected: true, folders: [], platform: "android"),
                SampleComputer(workstationId, "Sample laptop", connected: true),
            ]);
        var model = Model();

        await model.Open();

        var phone = model.Computers.Single(row => row.Id == laptopId);
        phone.OffersFolders.Should().BeFalse("a phone offers no folders, so it says nothing about them");
        phone.ScreenWords.Should().Be("Offers its screen to bots.");
        var paused = model.Computers.Single(row => row.Id == desktopId);
        paused.OffersFolders.Should().BeFalse();
        paused.ScreenWords.Should().Be("Does not offer its screen right now.");
        var laptop = model.Computers.Single(row => row.Id == workstationId);
        laptop.OffersFolders.Should().BeTrue();
        laptop.ScreenWords.Should().BeNull();
        ComputersViewModel.ScreenToolsSentence.Should().Be(
            "A bot can use it once its tools under \"Your computers\" are on. Open the bot, then Tools.");
        ComputersViewModel.ScreenToolsSentence.Should().Contain(ToolsSectionViewModel.ComputersGroup);
        ComputersViewModel.OpenBotsWords.Should().Be("Open your bots");
        ComputersViewModel.BotsAddress.Should().Be("/bots");
    }

    [Fact]
    public async Task A_browser_says_which_tool_and_conversation_make_it_available()
    {
        Server.Answer(
            "GET",
            connectors,
            (ConnectorSummary[])
            [
                SampleComputer(laptopId, "Sample browser", connected: true, folders: [], platform: "chromium"),
            ]);
        var model = Model();

        await model.Open();

        var browser = model.Computers.Single();
        browser.BotsWords.Should().Be("Every bot is eligible for this browser.");
        ComputersViewModel.BrowserToolsSentence.Should().Be(
            "A bot also needs \"Use my browser\" set to Ask or Allow under Tools > Your computers. Start in a private chat with the bot.");
        var page = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Computers/ComputersPage.cs").Text;
        page.Should().Contain("row.Platform is \"chromium\"")
            .And.Contain("ComputersViewModel.BrowserToolsSentence")
            .And.Contain("Text = ComputersViewModel.OpenBotsWords");
    }

    [Fact]
    public async Task Adding_shows_the_command_built_from_the_signed_in_origin_and_both_sentences()
    {
        var model = Model(signedInOrigin: () => new Uri("https://drover.example/"));
        await model.Open();

        model.PairingOpen.Should().BeFalse("the pairing sheet stays collapsed until Add a computer is pressed");
        model.PairingCommand.Should().BeNull();

        await model.AddComputer();

        model.PairingOpen.Should().BeTrue();
        model.PairingLoading.Should().BeFalse();
        model.PairingExpired.Should().BeFalse();
        model.PairingProblem.Should().BeNull();
        model.PairingCommand.Should().Be("drover-connector https://drover.example ABCD-EFGH-JKLM");
        ComputersViewModel.PairingInstructions.Should().Be(
            "Run this on that computer, in the folder to share. The code works once, for 10 minutes.");
        ComputersViewModel.PairingPrivacyNotice.Should().Be(
            "What a bot reads or prints there is sent to this server and to the bot's model.");
        Server.Addresses.Should().Contain($"POST {connectors}/pairing");

        var customPortModel = Model(signedInOrigin: () => new Uri("https://home.example:8443/"));
        await customPortModel.Open();
        await customPortModel.AddComputer();
        customPortModel.PairingCommand.Should().Be("drover-connector https://home.example:8443 ABCD-EFGH-JKLM");
    }

    [Fact]
    public async Task An_expired_code_says_its_sentence()
    {
        var model = Model(signedInOrigin: () => new Uri("https://drover.example/"));
        await model.Open();
        await model.AddComputer();

        model.PairingExpired.Should().BeFalse();
        model.PairingCommand.Should().Be("drover-connector https://drover.example ABCD-EFGH-JKLM");

        time.Advance(TimeSpan.FromMinutes(10));
        await Eventually(() => model.PairingExpired);

        model.PairingExpired.Should().BeTrue();
        model.PairingCommand.Should().BeNull("an expired code is no longer shown as a runnable command");
        ComputersViewModel.PairingExpiredSentence.Should().Be(
            "That code has run out. Add the computer again for a new one.");
    }

    [Fact]
    public async Task A_row_says_connected_or_last_seen_in_words()
    {
        Server.Answer(
            "GET",
            connectors,
            (ConnectorSummary[])
            [
                SampleComputer(
                    laptopId,
                    "Sam's laptop",
                    connected: true,
                    lastSeenAt: now.AddSeconds(-15),
                    folders: [new("site", "~/projects/site"), new("docs", "~/projects/docs")]),
                SampleComputer(
                    desktopId,
                    "Office desktop",
                    connected: false,
                    lastSeenAt: now.AddHours(-2),
                    folders: [new("work", "/Users/sam/work")]),
                SampleComputer(
                    workstationId,
                    "Bench computer",
                    connected: false,
                    lastSeenAt: null,
                    folders: []),
            ]);
        var model = Model();

        await model.Open();

        model.Computers.Should().HaveCount(3);
        model.Computers[0].Connected.Should().BeTrue();
        model.Computers[0].StatusText.Should().Be("Connected");
        model.Computers[0].Folders.Should().Equal("~/projects/site", "~/projects/docs");

        model.Computers[1].Connected.Should().BeFalse();
        model.Computers[1].StatusText.Should().Be("Last seen 2 hours ago");
        model.Computers[1].Folders.Should().Equal("/Users/sam/work");

        model.Computers[2].Connected.Should().BeFalse();
        model.Computers[2].StatusText.Should().Be("Not connected yet");
        model.Computers[2].Folders.Should().BeEmpty();

        ComputersViewModel.FormatStatus(false, now.AddSeconds(-20), now).Should().Be("Last seen just now");
        ComputersViewModel.FormatStatus(false, now.AddMinutes(-1), now).Should().Be("Last seen a minute ago");
        ComputersViewModel.FormatStatus(false, now.AddMinutes(-14), now).Should().Be("Last seen 14 minutes ago");
        ComputersViewModel.FormatStatus(false, now.AddHours(-1), now).Should().Be("Last seen an hour ago");
        ComputersViewModel.FormatStatus(false, now.AddDays(-3), now).Should().Be("Last seen 3 days ago");
    }

    [Fact]
    public async Task A_row_says_when_routines_or_shared_conversations_are_allowed()
    {
        Server.Answer(
            "GET",
            connectors,
            (ConnectorSummary[])
            [
                SampleComputer(laptopId, "Default laptop", allowRoutines: false, allowShared: false),
                SampleComputer(desktopId, "Routines desktop", allowRoutines: true, allowShared: false),
                SampleComputer(workstationId, "Shared workstation", allowRoutines: false, allowShared: true),
                SampleComputer(studioId, "Both studio", allowRoutines: true, allowShared: true),
            ]);
        var model = Model();

        await model.Open();

        model.Computers[0].Allowances.Should().BeEmpty();
        model.Computers[1].Allowances.Should().Equal(ComputersViewModel.RoutinesAllowedWords);
        model.Computers[2].Allowances.Should().Equal(ComputersViewModel.SharedConversationsAllowedWords);
        model.Computers[3].Allowances.Should().Equal(
            ComputersViewModel.RoutinesAllowedWords,
            ComputersViewModel.SharedConversationsAllowedWords);
    }

    [Fact]
    public async Task Remove_deletes_and_the_row_goes()
    {
        Server.Answer(
            "GET",
            connectors,
            (ConnectorSummary[])
            [
                SampleComputer(laptopId, "Sam's laptop", connected: true),
                SampleComputer(desktopId, "Office desktop", connected: false, lastSeenAt: now.AddHours(-2)),
            ]);
        Server.Answer("DELETE", $"{connectors}/{laptopId}", HttpStatusCode.NoContent);
        Server.Answer("DELETE", $"{connectors}/{desktopId}", HttpStatusCode.NoContent);
        var model = Model();
        await model.Open();

        await model.Remove(laptopId);

        Server.Addresses.Should().Contain($"DELETE {connectors}/{laptopId}");
        model.Computers.Select(row => row.Id).Should().Equal(desktopId);
        model.IsEmpty.Should().BeFalse();

        await model.Remove(desktopId);

        Server.Addresses.Should().Contain($"DELETE {connectors}/{desktopId}");
        model.Computers.Should().BeEmpty();
        model.IsEmpty.Should().BeTrue();
    }

    [Fact]
    public async Task Every_control_has_an_accessible_name()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sam's laptop", connected: true)]);
        var model = Model(signedInOrigin: () => new Uri("https://drover.example/"));
        await model.Open();
        await model.AddComputer();

        ComputersViewModel.ScreenTitle.Should().Be("Computers");
        ComputersViewModel.AddComputerWords.Should().Be("Add a computer");
        ComputersViewModel.TryAgainWords.Should().Be("Try again");
        ComputersViewModel.CopyCommandLabel.Should().Be("Copy the command");
        ComputersViewModel.RemoveWords.Should().Be("Remove");
        ComputersViewModel.PairingSheetTitle.Should().Be("Add a computer");
        model.Computers.Single().RemoveLabel.Should().Be("Remove Sam's laptop");
        ComputersViewModel.CommandAccessibleName(model.PairingCommand!).Should().Be(
            "Pairing command: drover-connector https://drover.example ABCD-EFGH-JKLM");

        var page = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Computers/ComputersPage.cs").Text;
        page.Should().Contain("Label = ComputersViewModel.CopyCommandLabel", "CopyButton carries its accessible name");
        page.Should().Contain("AutomationProperties.SetName(addComputer, ComputersViewModel.AddComputerWords)");
        page.Should().Contain("AutomationProperties.SetName(remove, row.RemoveLabel)");
        page.Should().Contain("AutomationProperties.SetName(words, ComputersViewModel.CommandAccessibleName(command))");
        page.Should().Contain("AutomationProperties.SetName(button, label)");
        page.Should().Contain("Title = ComputersViewModel.PairingSheetTitle");
        page.Should().Contain("\"DvOk\"").And.Contain("\"DvText3\"");

        var menu = Repository.NativeFiles(".cs").Single(file => file.Path == "Session/AccountMenu.cs").Text;
        menu.Should().Contain("ComputersViewModel.ScreenTitle").And.Contain("Addresses.Computers");
    }

    [Fact]
    public async Task Without_a_desktop_there_is_no_card_for_this_computer()
    {
        var model = Model();

        await model.Open();

        model.OffersThisComputer.Should().BeFalse();
        model.ThisComputer.Should().Be(ThisComputerState.NotShared);
    }

    [Fact]
    public async Task On_a_desktop_this_computer_has_its_own_card_and_the_list_shows_the_others()
    {
        Server.Answer(
            "GET",
            connectors,
            (ConnectorSummary[])
            [
                SampleComputer(laptopId, "Sam's laptop", connected: true),
                SampleComputer(desktopId, "Office desktop", connected: false, lastSeenAt: now.AddHours(-2)),
            ]);
        var here = new FakeThisComputer { Current = new ThisComputerState(true, laptopId, ["/home/sam/site"], false, false) };
        var model = Model(here);

        await model.Open();

        model.OffersThisComputer.Should().BeTrue();
        model.ThisComputer.Folders.Should().Equal("/home/sam/site");
        model.ThisComputerStatus.Should().Be(ComputersViewModel.ConnectedWords, "the server's own words for this computer");
        model.OtherComputers.Select(row => row.Id).Should().Equal([desktopId], "this computer is shown once, in its own card");
        model.IsEmpty.Should().BeFalse();
        ComputersViewModel.ThisComputerTitle.Should().Be("This computer");
        ComputersViewModel.LetBotsWorkWords.Should().Be("Let bots work on this computer");
        ComputersViewModel.RoutinesSwitchWords.Should().Be("Routines can use this computer");
        ComputersViewModel.SharedSwitchWords.Should().Be("Shared conversations can use this computer");
        ComputersViewModel.SwitchesSentence.Should().Be("Only this computer can turn these on.");
        ComputersViewModel.StopSharingWords.Should().Be("Stop letting bots work here");
        ComputersViewModel.RemoveFolderAccessibleName("/home/sam/site").Should().Be("Stop offering /home/sam/site");
    }

    [Fact]
    public async Task On_a_desktop_with_no_other_computer_the_list_says_so()
    {
        var model = Model(new FakeThisComputer());

        await model.Open();

        model.IsEmpty.Should().BeTrue();
        ComputersViewModel.OtherEmptySentence.Should().Be("No other computers yet. Add one to let a bot work in a folder on it.");
    }

    [Fact]
    public async Task The_button_pairs_this_computer_and_the_list_is_read_again_once()
    {
        var here = new FakeThisComputer();
        var model = Model(here);
        await model.Open();
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sam's laptop", connected: true)]);
        here.Paired = new ThisComputerState(true, laptopId, ["/home/sam/site"], false, false);

        await model.AddFolder();

        here.Asked.Should().Equal($"add {SpaceId}");
        model.ThisComputer.Shared.Should().BeTrue();
        model.PairingOpen.Should().BeFalse("no pairing sheet and no code on this computer");
        Server.Addresses.Count(address => address == $"GET {connectors}").Should().Be(2);
        model.ThisComputerStatus.Should().Be(ComputersViewModel.ConnectedWords);
        model.OtherComputers.Should().BeEmpty();

        here.Raise();
        Server.Addresses.Count(address => address == $"GET {connectors}").Should().Be(2, "the list is read again once for each pairing");
    }

    [Fact]
    public async Task The_switches_and_stopping_go_to_this_computer_only()
    {
        var here = new FakeThisComputer { Current = new ThisComputerState(true, laptopId, ["/home/sam/site"], false, false) };
        var model = Model(here);
        await model.Open();
        var before = Server.Addresses.Count;

        await model.SetAllowRoutines(true);
        await model.SetAllowShared(true);
        await model.RemoveFolder("/home/sam/site");

        here.Asked.Should().Equal($"routines {SpaceId} True", $"shared {SpaceId} True", $"remove {SpaceId} /home/sam/site");
        Server.Addresses.Count.Should().Be(before, "the two switches are set on this computer, never through the server's routes");

        await model.StopSharing();

        here.Asked.Should().EndWith($"stop {SpaceId}");
    }

    #endregion

    #region This Computer's Screen

    [Fact]
    public async Task Nothing_about_the_screen_is_shown_until_this_computer_is_paired_or_in_a_build_without_it()
    {
        var here = new FakeThisComputer { Shown = Ready() };
        var model = Model(here);
        await model.Open();

        model.ScreenState.Should().Be(ScreenCardState.Hidden, "the screen is offered through this space's connector, and there is none yet");
        model.ScreenExplanation.Should().BeNull();
        model.ScreenCheckRows.Should().BeEmpty();
        model.AllowedApps.Should().BeEmpty();

        here.Current = Paired();
        here.Shown = ThisScreenState.None with { Allowed = true, Apps = [new("com.sample.mail", "Sample mail")] };
        here.Raise();

        model.ScreenState.Should().Be(ScreenCardState.Hidden, "a build with no screen driver offers no switch that would do nothing");
        model.CanAllowScreen.Should().BeFalse();
        model.ShowsTakeOver.Should().BeFalse();
        model.AllowedApps.Should().BeEmpty();
        await model.SetAllowScreen(true);
        here.Asked.Should().NotContain("screen True");
    }

    [Fact]
    public async Task Off_says_what_turning_it_on_shares_and_how_to_stop_a_bot()
    {
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() };
        var model = Model(here);
        await model.Open();

        model.ScreenState.Should().Be(ScreenCardState.Off);
        model.CanAllowScreen.Should().BeTrue();
        model.ScreenExplanation.Should().Be(
            "A bot you allow can see the apps on this screen and use them. What it sees goes to the bot's model. To stop it, press Pause here or click into the window it is using.",
            "Esc is promised only where this computer made it a stop key");
        model.ScreenCheckRows.Should().BeEmpty();
        model.ScreenActivity.Should().BeNull();
        model.ShowsTakeOver.Should().BeFalse("the second switch is there only while the first is on");
        here.Checks.Should().Be(1, "opening the card asks the system again");

        here.Shown = Ready() with { EscStops = true };
        here.Raise();

        model.ScreenExplanation.Should().Be(
            "A bot you allow can see the apps on this screen and use them. What it sees goes to the bot's model. To stop it, press Esc, press Pause here, or click into the window it is using.");
    }

    [Fact]
    public async Task On_shows_the_second_switch_and_both_are_set_on_this_computer_only()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sample laptop", connected: true)]);
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() };
        var model = Model(here);
        await model.Open();
        var before = Server.Addresses.Count;

        await model.SetAllowScreen(true);
        here.Shown = Ready() with { Allowed = true };
        here.Raise();

        model.ScreenState.Should().Be(ScreenCardState.On);
        model.ShowsTakeOver.Should().BeTrue();
        model.ScreenActivity.Should().BeNull("nothing is said about a bot while none uses the screen");

        await model.SetTakeOver(true);
        await model.SetAllowScreen(false);

        here.Asked.Should().Equal("screen True", "take over True", "screen False");
        Server.Addresses.Count.Should().Be(before, "the switches are kept on this computer; the server hears of the screen from the connector");
    }

    [Theory]
    [InlineData(ScreenReadiness.MissingPermission, ScreenCardState.MissingPermission, ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing, ScreenCheckPanel.MacAccessibilityMissingSentence)]
    [InlineData(ScreenReadiness.RestartNeeded, ScreenCardState.RestartNeeded, ScreenCheckKind.MacScreenRecording, ScreenFinding.ScreenRecordingNeedsRestart, ScreenCheckPanel.MacRestartNeededSentence)]
    public async Task On_with_something_missing_says_what_and_what_to_do(
        ScreenReadiness readiness,
        ScreenCardState state,
        ScreenCheckKind kind,
        ScreenFinding finding,
        string sentence)
    {
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() with { Readiness = readiness, Checks = [new(kind, finding)] } };
        var model = Model(here);
        await model.Open();

        model.ScreenState.Should().Be(ScreenCardState.Off, "nothing is asked of the system until the person turns the switch on");
        model.ScreenCheckRows.Should().BeEmpty("no check is listed before the person asks for the screen");

        here.Shown = here.Shown with { Allowed = true };
        here.Raise();

        model.ScreenState.Should().Be(state);
        model.ScreenCheckRows.Should().ContainSingle().Which.Should().Match<ScreenCheckRow>(row =>
            row.Sentence == sentence && row.Status == "Not passed" && row.FixWords != null);
        model.ScreenCheckSummary.Should().Be("1 check has not passed");
        model.CanTestScreen.Should().BeFalse("the test waits for every check");
        model.CanAllowScreen.Should().BeTrue("the person can turn it off again");
        model.ScreenExplanation.Should().StartWith(ComputersViewModel.ScreenSentence);
        model.ScreenActivity.Should().BeNull();
    }

    [Theory]
    [InlineData(ScreenReadiness.UnsignedBuild, ScreenCardState.UnsignedBuild, ScreenCheckKind.MacBuild, ScreenFinding.UnsignedBuild, ComputersViewModel.UnsignedBuildSentence)]
    [InlineData(ScreenReadiness.DesktopNotSupported, ScreenCardState.DesktopNotSupported, ScreenCheckKind.LinuxSession, ScreenFinding.DesktopNotSupported, "Your desktop does not let apps control other windows yet.")]
    [InlineData(ScreenReadiness.NoDesktopSession, ScreenCardState.NoDesktopSession, ScreenCheckKind.WindowsSession, ScreenFinding.NoDesktopSession, ComputersViewModel.NoDesktopSessionSentence)]
    [InlineData(ScreenReadiness.ProtectedFolder, ScreenCardState.ProtectedFolder, ScreenCheckKind.DriverFolder, ScreenFinding.ProtectedFolder, ComputersViewModel.ProtectedFolderSentence)]
    public async Task Where_the_screen_can_never_be_offered_the_switch_cannot_be_turned_and_the_card_says_why(
        ScreenReadiness readiness,
        ScreenCardState state,
        ScreenCheckKind kind,
        ScreenFinding finding,
        string sentence)
    {
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() with { Readiness = readiness, Checks = [new(kind, finding)] } };
        var model = Model(here);
        await model.Open();

        model.ScreenState.Should().Be(state);
        model.ScreenCheckRows.Should().ContainSingle("the reason is said though the switch is off, because it cannot be turned")
            .Which.Should().Match<ScreenCheckRow>(row => row.Sentence == sentence && row.Fix == ScreenFix.None && row.FixWords == null);
        model.CanAllowScreen.Should().BeFalse();
        model.ScreenExplanation.Should().BeNull("nothing is promised about a screen that cannot be shared");
        model.ShowsTakeOver.Should().BeFalse();

        await model.SetAllowScreen(true);

        here.Asked.Should().NotContain("screen True");
    }

    [Fact]
    public async Task While_the_screen_is_made_ready_the_card_says_so_and_a_start_that_was_refused_says_why()
    {
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() with { Allowed = true, Starting = true } };
        var model = Model(here);
        await model.Open();

        model.ScreenCheckRows.Should().BeEmpty("the fake reports no line yet");

        here.Shown = here.Shown with { Checks = [new(ScreenCheckKind.Driver, ScreenFinding.Checking)] };
        here.Raise();
        model.ScreenCheckRows.Should().ContainSingle().Which.Should().Match<ScreenCheckRow>(row =>
            row.Sentence == "Getting this screen ready. The first time, Drover downloads its screen driver."
            && row.Status == "Checking" && row.Waiting && row.FixWords == null);

        var refused = "The screen driver on this computer is not the file Drover expects, so it was not started.";
        here.Shown = here.Shown with { Starting = false, Problem = refused, Checks = [new(ScreenCheckKind.Driver, ScreenFinding.DriverFailed)] };
        here.Raise();

        model.ScreenCheckRows.Should().ContainSingle().Which.Should().Match<ScreenCheckRow>(row =>
            row.Sentence == refused && row.Status == "Not passed" && row.FixWords == "Try again");
        await model.FixScreen(ScreenFix.TryAgain);
        await model.FixScreen(ScreenFix.None);
        here.Asked.Should().Equal("fix TryAgain");

        here.Shown = Ready() with { Starting = true, Checks = [new(ScreenCheckKind.Driver, ScreenFinding.Checking)] };
        here.Raise();
        model.ScreenCheckRows.Should().BeEmpty("a screen that is off is not being made ready");
    }

    [Theory]
    [InlineData(ScreenCheckKind.Driver, ScreenFinding.Passed, "The screen driver is the file Drover expects, and it answers.", "Passed", null)]
    [InlineData(ScreenCheckKind.Driver, ScreenFinding.NotCheckedYet, "The screen driver is fetched and checked once the other checks pass.", "Not checked yet", null)]
    [InlineData(ScreenCheckKind.Driver, ScreenFinding.DriverFailed, "This computer's screen could not be started.", "Not passed", "Try again")]
    [InlineData(ScreenCheckKind.WindowsSession, ScreenFinding.Passed, "Drover runs in your own desktop session.", "Passed", null)]
    [InlineData(ScreenCheckKind.DriverFolder, ScreenFinding.Passed, "Windows can start the screen driver from the folder it is kept in.", "Passed", null)]
    [InlineData(ScreenCheckKind.MacBuild, ScreenFinding.Passed, "This is a signed build of Drover, so macOS keeps what you allow it.", "Passed", null)]
    [InlineData(ScreenCheckKind.MacAccessibility, ScreenFinding.Passed, "macOS lets Drover use other apps' windows.", "Passed", null)]
    [InlineData(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing, ScreenCheckPanel.MacAccessibilityMissingSentence, "Not passed", "Open Accessibility settings")]
    [InlineData(ScreenCheckKind.MacScreenRecording, ScreenFinding.Passed, "macOS lets Drover see this screen.", "Passed", null)]
    [InlineData(ScreenCheckKind.MacScreenRecording, ScreenFinding.ScreenRecordingMissing, ScreenCheckPanel.MacScreenRecordingMissingSentence, "Not passed", "Open Screen Recording settings")]
    [InlineData(ScreenCheckKind.MacScreenRecording, ScreenFinding.ScreenRecordingNeedsRestart, "macOS counts Screen Recording only after Drover starts again.", "Not passed", "Restart Drover")]
    [InlineData(ScreenCheckKind.LinuxSession, ScreenFinding.Passed, "The screen driver can use this desktop session.", "Passed", null)]
    [InlineData(ScreenCheckKind.LinuxSession, ScreenFinding.NoSession, ScreenCheckPanel.LinuxNoSessionSentence, "Not passed", null)]
    [InlineData(ScreenCheckKind.LinuxAccessibility, ScreenFinding.Passed, "The accessibility service (AT-SPI) is running.", "Passed", null)]
    [InlineData(ScreenCheckKind.LinuxAccessibility, ScreenFinding.AccessibilityNotRunning, ScreenCheckPanel.LinuxAccessibilityNotRunningSentence, "Not passed", "Turn on accessibility")]
    [InlineData(ScreenCheckKind.LinuxAccessibility, ScreenFinding.AccessibilityNotInstalled, ScreenCheckPanel.LinuxAccessibilityNotInstalledSentence, "Not passed", null)]
    [InlineData(ScreenCheckKind.LinuxPortal, ScreenFinding.Passed, "The desktop portal is running, which is how this desktop lets the screen driver in.", "Passed", null)]
    [InlineData(ScreenCheckKind.LinuxPortal, ScreenFinding.PortalNotRunning, ScreenCheckPanel.LinuxPortalNotRunningSentence, "Not passed", null)]
    public async Task Every_check_line_says_its_sentence_its_state_and_at_most_one_fix(
        ScreenCheckKind kind,
        ScreenFinding finding,
        string sentence,
        string status,
        string? fix)
    {
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() with { Allowed = true, Checks = [new(kind, finding)] } };
        var model = Model(here);
        await model.Open();

        var row = model.ScreenCheckRows.Should().ContainSingle().Subject;
        row.Sentence.Should().Be(sentence).And.EndWith(".", "a line is a whole sentence");
        row.Status.Should().Be(status);
        row.FixWords.Should().Be(fix);
        row.Passed.Should().Be(finding is ScreenFinding.Passed);

        if (fix is not null)
        {
            await model.FixScreen(row.Fix);
            here.Asked.Should().Equal($"fix {row.Fix}");
        }
    }

    [Fact]
    public async Task A_desktop_the_driver_cannot_use_is_named_in_its_line()
    {
        var here = new FakeThisComputer
        {
            Current = Paired(),
            Shown = Ready() with
            {
                Readiness = ScreenReadiness.DesktopNotSupported,
                Checks = [new(ScreenCheckKind.LinuxSession, ScreenFinding.DesktopNotSupported, "Wayland on a sample desktop")],
            },
        };
        var model = Model(here);
        await model.Open();

        model.ScreenCheckRows.Should().ContainSingle().Which.Sentence.Should().Be(
            "This desktop session is Wayland on a sample desktop. Your desktop does not let apps control other windows yet.");

        here.Shown = Ready() with { Allowed = true, Checks = [new(ScreenCheckKind.LinuxSession, ScreenFinding.Passed, "X11")] };
        here.Raise();
        model.ScreenCheckRows.Should().ContainSingle().Which.Sentence.Should().Be("This desktop session is X11, which the screen driver can use.");
    }

    [Fact]
    public async Task While_a_check_has_not_passed_the_system_is_asked_again_every_second_and_not_once_all_pass()
    {
        var here = new FakeThisComputer
        {
            Current = Paired(),
            Shown = Ready() with
            {
                Allowed = true,
                Readiness = ScreenReadiness.MissingPermission,
                Checks = [new(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing)],
            },
        };
        var model = Model(here);
        await model.Open();
        here.Checks.Should().Be(1, "opening the card asks once");

        time.Advance(ComputersViewModel.ScreenCheckEvery);
        await Eventually(() => here.Checks == 2);
        time.Advance(ComputersViewModel.ScreenCheckEvery);
        await Eventually(() => here.Checks == 3);

        here.Shown = Ready() with { Allowed = true, Checks = [new(ScreenCheckKind.MacAccessibility, ScreenFinding.Passed)] };
        here.Raise();
        model.ScreenCheckSummary.Should().Be("Every check passes", "the permission the person gave shows without a press");
        time.Advance(ComputersViewModel.ScreenCheckEvery * 3);
        await Task.Yield();
        here.Checks.Should().Be(3, "nothing is asked while every check passes");

        here.Shown = here.Shown with { Checks = [new(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing)] };
        model.Leave();
        time.Advance(ComputersViewModel.ScreenCheckEvery * 3);
        await Task.Yield();
        here.Checks.Should().Be(3, "a card that was left asks nothing");
    }

    [Fact]
    public async Task The_self_test_is_offered_once_every_check_passed_and_says_how_it_went()
    {
        var here = new FakeThisComputer
        {
            Current = Paired(),
            Shown = Ready() with { Allowed = true, Checks = [new(ScreenCheckKind.Driver, ScreenFinding.Checking)] },
        };
        var model = Model(here);
        await model.Open();

        model.CanTestScreen.Should().BeFalse();
        await model.TestScreen();
        here.Asked.Should().BeEmpty("a test that is not offered asks nothing");

        here.Shown = here.Shown with { Checks = [new(ScreenCheckKind.Driver, ScreenFinding.Passed)] };
        here.Raise();
        model.CanTestScreen.Should().BeTrue();
        model.ScreenTestResult.Should().BeNull("no test was run yet");

        await model.TestScreen();
        here.Asked.Should().Equal("test");

        here.Shown = here.Shown with { SelfTest = ScreenSelfTest.Running };
        here.Raise();
        model.CanTestScreen.Should().BeFalse("one test at a time");
        model.ScreenTestResult.Should().Be("The screen driver is reading a small window Drover opened and clicking its button.");

        here.Shown = here.Shown with { SelfTest = ScreenSelfTest.Passed };
        here.Raise();
        model.ScreenTestResult.Should().Be("The test passed: the screen driver read Drover's test window and clicked its button.");

        here.Shown = here.Shown with { SelfTest = ScreenSelfTest.Failed };
        here.Raise();
        model.ScreenTestResult.Should().Be("The test did not pass: the screen driver could not read Drover's test window and click its button.");
        model.CanTestScreen.Should().BeTrue("a failed test can be run again");

        here.Shown = here.Shown with { InUse = true, Bot = "Sample bot" };
        here.Raise();
        model.CanTestScreen.Should().BeFalse("the test uses the screen, and a bot holds it");
    }

    [Fact]
    public async Task In_use_names_the_bot_and_the_app_with_pause_and_paused_offers_resume()
    {
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() with { Allowed = true, InUse = true, Bot = "Sample bot" } };
        var model = Model(here);
        await model.Open();

        model.ScreenState.Should().Be(ScreenCardState.InUse);
        model.ScreenActivity.Should().Be("Sample bot is using this screen", "before its first action in an app");

        here.Shown = here.Shown with { App = "Sample mail" };
        here.Raise();
        model.ScreenActivity.Should().Be("Sample bot is using Sample mail");

        model.PauseScreen();
        here.Shown = here.Shown with { Paused = true };
        here.Raise();

        model.ScreenState.Should().Be(ScreenCardState.Paused);
        model.ScreenActivity.Should().Be("Paused");

        model.ResumeScreen();
        here.Shown = here.Shown with { Paused = false, InUse = false, Bot = null, App = null };
        here.Raise();

        model.ScreenState.Should().Be(ScreenCardState.On);
        here.Asked.Should().Equal("pause", "resume");
        ComputersViewModel.UsingWords(null, "Sample mail").Should().Be("A bot is using Sample mail", "an older server sends no name");
    }

    [Fact]
    public async Task A_screen_that_could_not_start_says_so()
    {
        const string Problem = "A sample reason the screen did not start.";
        var here = new FakeThisComputer
        {
            Current = Paired(),
            Shown = Ready() with { Allowed = true, Problem = Problem, Checks = [new(ScreenCheckKind.Driver, ScreenFinding.DriverFailed)] },
        };
        var model = Model(here);
        await model.Open();

        model.ScreenState.Should().Be(ScreenCardState.On);
        model.ScreenCheckRows.Should().ContainSingle().Which.Sentence.Should().Be(Problem);
    }

    [Fact]
    public async Task The_apps_bots_may_always_use_are_listed_and_removed_on_this_computer()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sample laptop", connected: true)]);
        IReadOnlyList<AllowedScreenApp> apps = [new("com.sample.mail", "Sample mail"), new("com.sample.notes", "Sample notes")];
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() with { Apps = apps } };
        var model = Model(here);
        await model.Open();
        var before = Server.Addresses.Count;

        model.ScreenState.Should().Be(ScreenCardState.Off);
        model.AllowedApps.Should().Equal(apps, "an app allowed earlier can be removed while the switch is off");

        model.RemoveAllowedApp("com.sample.mail");
        here.Shown = here.Shown with { Apps = [apps[1]] };
        here.Raise();

        here.Asked.Should().Contain("remove app com.sample.mail");
        model.AllowedApps.Should().Equal(apps[1]);
        Server.Addresses.Count.Should().Be(before, "the list is kept on this computer only");
    }

    [Fact]
    public async Task Advanced_holds_four_switches_that_start_off_and_each_says_what_it_risks()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sample laptop", connected: true)]);
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() };
        var model = Model(here);
        await model.Open();
        var before = Server.Addresses.Count;

        model.ScreenFreedoms.Should().BeEmpty("there is nothing to loosen on a screen that is off");
        await model.SetScreenFreedom(ScreenFreedom.EveryApp, true);
        here.Asked.Should().NotContain(asked => asked.StartsWith("freedom", StringComparison.Ordinal));

        here.Shown = here.Shown with { Allowed = true };
        here.Raise();

        model.ScreenFreedoms.Should().Equal(
            new ScreenFreedomRow(ScreenFreedom.EveryApp, "Always allow every app", "Bots stop asking before they use an app, so a bot can act in any app that is open.", false),
            new ScreenFreedomRow(
                ScreenFreedom.GuardedApps,
                "Let bots into password, banking, terminal and settings apps",
                "A bot can then see and change what those apps hold, and run commands in a terminal.",
                false),
            new ScreenFreedomRow(
                ScreenFreedom.AnyKeys,
                "Let bots press any key combination",
                "A bot can then lock the screen, sign you out, open a place to run commands, or delete for good.",
                false),
            new ScreenFreedomRow(ScreenFreedom.AnyText, "Let bots type any text", "A bot can then type a command that destroys data or runs a download.", false));
        model.ScreenFreedomsSummary.Should().Be("Every safeguard is on");
        ComputersViewModel.AdvancedTitle.Should().Be("Advanced");
        ComputersViewModel.FreedomsSentence.Should().Contain("no bot and no server can change them");

        await model.SetScreenFreedom(ScreenFreedom.EveryApp, true);
        await model.SetScreenFreedom(ScreenFreedom.AnyText, true);
        await model.SetScreenFreedom(ScreenFreedom.AnyText, false);

        here.Asked.Should().ContainInOrder("freedom EveryApp True", "freedom AnyText True", "freedom AnyText False");
        Server.Addresses.Count.Should().Be(before, "these are kept on this computer only");

        here.Shown = here.Shown with { Freedoms = [ScreenFreedom.EveryApp] };
        here.Raise();
        model.ScreenFreedoms.Select(row => row.On).Should().Equal(true, false, false, false);
        model.ScreenFreedomsSummary.Should().Be("1 safeguard is off", "a safeguard that is off is said while Advanced is closed");

        here.Shown = here.Shown with { Freedoms = [ScreenFreedom.EveryApp, ScreenFreedom.AnyKeys, ScreenFreedom.AnyText] };
        here.Raise();
        model.ScreenFreedomsSummary.Should().Be("3 safeguards are off");
    }

    [Fact]
    public void Every_control_of_the_screen_has_words_and_an_accessible_name()
    {
        ComputersViewModel.ScreenSwitchWords.Should().Be("Let bots use this screen");
        ComputersViewModel.TakeOverSwitchWords.Should().Be("Let bots take over the screen");
        ComputersViewModel.AlwaysAllowedTitle.Should().Be("Apps bots may always use");
        ComputersViewModel.PauseWords.Should().Be("Pause");
        ComputersViewModel.ResumeWords.Should().Be("Resume");
        ComputersViewModel.PauseAccessibleName.Should().StartWith(ComputersViewModel.PauseWords, "a name a person can say starts with what the button shows");
        ComputersViewModel.ResumeAccessibleName.Should().StartWith(ComputersViewModel.ResumeWords);
        ComputersViewModel.RemoveAppAccessibleName("Sample mail").Should().Be("Remove Sample mail from the apps bots may always use");
        ScreenAppPromptViewModel.AllowOnceWords.Should().Be("Allow once");
        ScreenAppPromptViewModel.DontAllowWords.Should().Be("Don't allow");
        ScreenAppPromptViewModel.AlwaysAllowFor("Sample mail").Should().Be("Always allow Sample mail");
    }

    [Fact]
    public void The_question_for_an_app_names_the_bot_and_the_app_and_takes_one_of_three_answers()
    {
        var first = new ScreenAppRequest(Guid.Parse("0196f1a0-0000-7000-8000-0000000000e1"), "Sample bot", "Sample mail");
        var second = new ScreenAppRequest(Guid.Parse("0196f1a0-0000-7000-8000-0000000000e2"), "Sample bot", "Sample notes");
        var third = new ScreenAppRequest(Guid.Parse("0196f1a0-0000-7000-8000-0000000000e3"), "A bot", "Sample files");
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() with { Allowed = true } };
        var prompt = new ScreenAppPromptViewModel(here);
        List<string?> told = [];
        prompt.PropertyChanged += (_, changed) => told.Add(changed.PropertyName);

        prompt.Open.Should().BeFalse("nothing asks until a bot acts in an app");
        prompt.Question.Should().BeNull();

        here.Shown = here.Shown with { Asking = [first, second, third] };
        here.Raise();

        told.Should().Contain(nameof(ScreenAppPromptViewModel.Open));
        prompt.Open.Should().BeTrue();
        prompt.Question.Should().Be("Sample bot needs your yes to use Sample mail.");
        prompt.AlwaysAllowWords.Should().Be("Always allow Sample mail");

        prompt.Answer(ScreenAppChoice.AllowOnce);
        here.Shown = here.Shown with { Asking = [second, third] };
        here.Raise();
        prompt.Question.Should().Be("Sample bot needs your yes to use Sample notes.", "the next request waits its turn");

        prompt.Answer(ScreenAppChoice.AlwaysAllow);
        here.Shown = here.Shown with { Asking = [third] };
        here.Raise();
        prompt.Question.Should().Be("A bot needs your yes to use Sample files.");

        prompt.Answer(ScreenAppChoice.DontAllow);
        here.Shown = here.Shown with { Asking = [] };
        here.Raise();

        prompt.Open.Should().BeFalse();
        prompt.Answer(ScreenAppChoice.AllowOnce);
        here.Asked.Should().Equal(
            [$"answer {first.Id} AllowOnce", $"answer {second.Id} AlwaysAllow", $"answer {third.Id} DontAllow"],
            "an answer goes to the request it was given for, and nothing is answered when nothing asks");
    }

    [Fact]
    public void Closing_the_question_allows_nothing()
    {
        var request = new ScreenAppRequest(Guid.Parse("0196f1a0-0000-7000-8000-0000000000e1"), "Sample bot", "Sample mail");
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() with { Allowed = true, Asking = [request] } };
        var prompt = new ScreenAppPromptViewModel(here);

        prompt.Close();

        here.Asked.Should().Equal($"answer {request.Id} closed");
        new ScreenAppPromptViewModel().Open.Should().BeFalse("a phone or a browser is not one of the person's computers");
    }

    #endregion

    #region Chosen Bots

    [Fact]
    public async Task Each_computer_says_which_bots_can_use_it()
    {
        Server.Answer(
            "GET",
            connectors,
            (ConnectorSummary[])
            [
                SampleComputer(laptopId, "Sam's laptop"),
                SampleComputer(desktopId, "Office desktop") with { OnlyChosenBots = true, ChosenBots = [] },
                SampleComputer(workstationId, "Bench computer") with { OnlyChosenBots = true, ChosenBots = [new(writerId, "Sample writer")] },
            ]);
        var model = Model();

        await model.Open();

        model.Computers.Select(row => row.BotsWords).Should().Equal(
            "Every bot can use it.",
            "No bot can use it until you choose one.",
            "Only Sample writer can use it.");
        model.Computers[0].ChooseBotsLabel.Should().Be("Choose the bots that can use Sam's laptop");
        ComputersViewModel.ChooseBotsWords.Should().Be("Choose bots");
        ComputersViewModel.BotsWordsOf(true, ["A", "B"]).Should().Be("Only A and B can use it.");
        ComputersViewModel.BotsWordsOf(true, ["A", "B", "C"]).Should().Be("Only A, B and C can use it.");
        ComputersViewModel.BotsWordsOf(true, ["A", "B", "C", "D", "E"]).Should().Be("Only A, B, C and 2 more can use it.");
        ComputersViewModel.BotsWordsOf(false, ["A"]).Should().Be("Every bot can use it.", "ticks kept with the switch off decide nothing");
    }

    [Fact]
    public async Task Choosing_bots_sends_the_switch_and_the_ticks_once_on_save()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sam's laptop")]);
        Server.Answer("GET", bots, SampleBots());
        Server.Answer(
            "PUT",
            $"{connectors}/{laptopId}/bots",
            SampleComputer(laptopId, "Sam's laptop") with { OnlyChosenBots = true, ChosenBots = [new(writerId, "Sample writer")] });
        var model = Model();
        await model.Open();

        await model.OpenBots(laptopId);

        model.BotsOpen.Should().BeTrue();
        model.BotsSheetTitleWords.Should().Be("Bots that can use Sam's laptop");
        model.OnlyChosenDraft.Should().BeFalse();
        model.BotsSentence.Should().Be(ComputersViewModel.AllBotsSheetSentence);
        model.BotChoices.Select(choice => (choice.Name, choice.Chosen)).Should().Equal(("Sample helper", false), ("Sample writer", false));

        model.SetOnlyChosenBots(true);
        model.SetBotChosen(writerId, chosen: true);

        model.BotsSentence.Should().Be(ComputersViewModel.ChosenSheetSentence);
        model.BotChoices.Single(choice => choice.Id == writerId).Chosen.Should().BeTrue();
        Server.Sent("PUT", $"{connectors}/{laptopId}/bots").Should().BeEmpty("nothing is sent before Save");

        await model.SaveBots();

        var body = JsonElement.Parse(Server.Sent("PUT", $"{connectors}/{laptopId}/bots").Single());
        body.GetProperty("onlyChosenBots").GetBoolean().Should().BeTrue();
        body.GetProperty("botIds").EnumerateArray().Select(id => id.GetGuid()).Should().Equal(writerId);
        model.BotsOpen.Should().BeFalse();
        model.Computers.Single().BotsWords.Should().Be("Only Sample writer can use it.");
    }

    [Fact]
    public async Task Choosing_bots_for_a_browser_explains_the_separate_tool_grant()
    {
        var unfiltered = (ConnectorSummary[])
        [
            SampleComputer(laptopId, "Sample browser", connected: true, folders: [], platform: "chromium"),
        ];
        var chosen = (ConnectorSummary[])
        [
            unfiltered.Single() with { OnlyChosenBots = true, ChosenBots = [new(writerId, "Sample writer")] },
        ];
        Server.AnswerInTurn(
            "GET",
            connectors,
            unfiltered,
            chosen);
        Server.Answer("GET", bots, SampleBots());
        Server.Answer("PUT", $"{connectors}/{laptopId}/bots", chosen.Single());
        var model = Model();
        await model.Open();

        await model.OpenBots(laptopId);

        model.BotsSentence.Should().Be(ComputersViewModel.AllBrowserBotsSheetSentence);
        model.BotsSentence.Should().Contain("Use my browser").And.Contain("Ask or Allow").And.Contain("private chat");

        model.SetOnlyChosenBots(true);
        model.SetBotChosen(writerId, chosen: true);

        model.BotsSentence.Should().Be(ComputersViewModel.ChosenBrowserBotsSheetSentence);
        model.BotsSentence.Should().Contain("Only the bots you tick are eligible");
        ComputersViewModel.BrowserBotsWordsOf(true, ["A", "B"]).Should().Be(
            "Only A and B are eligible for this browser.");

        await model.SaveBots();

        model.Computers.Single().BotsWords.Should().Be("Only Sample writer is eligible for this browser.");

        await model.Load();

        model.Computers.Single().BotsWords.Should().Be("Only Sample writer is eligible for this browser.");
    }

    [Fact]
    public async Task Closing_the_sheet_drops_the_draft_and_sends_nothing()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sam's laptop") with { OnlyChosenBots = true, ChosenBots = [new(writerId, "Sample writer")] }]);
        Server.Answer("GET", bots, SampleBots());
        var model = Model();
        await model.Open();
        await model.OpenBots(laptopId);

        model.OnlyChosenDraft.Should().BeTrue();
        model.BotChoices.Single(choice => choice.Id == writerId).Chosen.Should().BeTrue("the sheet opens with the choice the server has");
        model.SetBotChosen(writerId, chosen: false);
        model.CloseBots();
        await model.OpenBots(laptopId);

        Server.Sent("PUT", $"{connectors}/{laptopId}/bots").Should().BeEmpty();
        model.BotChoices.Single(choice => choice.Id == writerId).Chosen.Should().BeTrue();
    }

    [Fact]
    public async Task Typing_finds_bots_by_name_and_says_when_none_has_it()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sam's laptop")]);
        Server.Answer("GET", bots, SampleBots());
        var model = Model();
        await model.Open();
        await model.OpenBots(laptopId);

        model.BotQuery = "WRIT";
        model.BotChoices.Select(choice => choice.Name).Should().Equal("Sample writer");

        model.BotQuery = "nobody";
        model.BotChoices.Should().BeEmpty();
        model.NoBots.Should().BeFalse();
        ComputersViewModel.NoBotFoundWords.Should().Be("No bot has that name.");
        ComputersViewModel.FindBotLabel.Should().Be("Find a bot");
    }

    [Fact]
    public async Task Loading_no_bots_and_failures_say_theirs_and_a_failed_save_keeps_the_sheet()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sam's laptop")]);
        var gate = Server.Hold("GET", bots);
        Server.Answer("GET", bots, Array.Empty<BotSummary>());
        var model = Model();
        await model.Open();

        var opening = model.OpenBots(laptopId);

        model.BotsLoading.Should().BeTrue();
        ComputersViewModel.BotsLoadingWords.Should().Be("Loading your bots.");
        gate.SetResult();
        await opening;
        model.BotsLoading.Should().BeFalse();
        model.NoBots.Should().BeTrue();
        ComputersViewModel.NoBotsWords.Should().Be("You have no bots yet. Make one on the Bots screen, then choose it here.");

        Server.Refuse("PUT", $"{connectors}/{laptopId}/bots", HttpStatusCode.BadRequest, "One of those bots is not in this space. Load the list again and choose.");
        model.SetOnlyChosenBots(true);
        await model.SaveBots();

        model.BotsOpen.Should().BeTrue();
        model.BotsProblem.Should().Be("One of those bots is not in this space. Load the list again and choose.");
        model.BotsSaving.Should().BeFalse();

        model.CloseBots();
        Server.Refuse("GET", bots, HttpStatusCode.InternalServerError, "The database is starting.");
        await model.OpenBots(laptopId);
        model.BotsLoading.Should().BeFalse();
        model.BotsLoadFailed.Should().BeTrue();
        model.CanSaveBots.Should().BeFalse("Save waits for the list it saves against");

        Server.Answer("GET", bots, SampleBots());
        await model.RetryBots();
        model.BotsLoadFailed.Should().BeFalse();
        model.CanSaveBots.Should().BeTrue();
        model.BotChoices.Should().HaveCount(2);
    }

    [Fact]
    public async Task This_computer_finds_its_own_row_for_the_bots_that_can_use_it()
    {
        Server.Answer("GET", connectors, (ConnectorSummary[])[SampleComputer(laptopId, "Sample laptop", connected: true) with { OnlyChosenBots = true, ChosenBots = [] }]);
        var here = new FakeThisComputer { Current = Paired(), Shown = Ready() };
        var model = Model(here);

        await model.Open();

        model.ThisComputerRow!.BotsWords.Should().Be("No bot can use it until you choose one.");
        model.OtherComputers.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private static BotSummary[] SampleBots() =>
    [
        new(writerId, "Sample writer", "sample-writer", string.Empty, Guid.Empty, "sample-model", "active"),
        new(helperId, "Sample helper", "sample-helper", string.Empty, Guid.Empty, "sample-model", "active"),
    ];

    private static ThisComputerState Paired() => new(true, laptopId, ["/home/sample/site"], false, false);

    private static ThisScreenState Ready() => new(ScreenReadiness.Ready, false, false, []);

    private ComputersViewModel Model(Func<Uri?>? signedInOrigin = null) =>
        new(Server.CreateApi(timeProvider: time, signedInOrigin: signedInOrigin), Session, time, NullLogger<ComputersViewModel>.Instance);

    private ComputersViewModel Model(IThisComputer here) =>
        new(Server.CreateApi(timeProvider: time), Session, time, NullLogger<ComputersViewModel>.Instance, here);

    private static ConnectorSummary SampleComputer(
        Guid id,
        string name,
        bool connected = false,
        DateTimeOffset? lastSeenAt = null,
        IReadOnlyList<ConnectorFolderItem>? folders = null,
        bool allowRoutines = false,
        bool allowShared = false,
        string platform = "macos",
        ConnectorScreenItem? screen = null) =>
        new(
            id,
            name,
            platform,
            "1.0.0",
            folders ?? [new("site", "~/projects/site")],
            [],
            allowRoutines,
            allowShared,
            connected,
            lastSeenAt,
            now.AddDays(-1),
            screen);

    #endregion

    #region Nested Types

    /// <summary>A desktop's own computer, which records what the screen asked of it.</summary>
    private sealed class FakeThisComputer : IThisComputer
    {
        #region Properties

        public event Action? Changed;

        public ThisComputerState Current { get; set; } = ThisComputerState.NotShared;

        public ThisComputerState? Paired { get; set; }

        public ThisScreenState Shown { get; set; } = ThisScreenState.None;

        public int Checks { get; private set; }

        public List<string> Asked { get; } = [];

        #endregion

        #region Public Methods

        public void Raise() => Changed?.Invoke();

        #endregion

        #region Interface Implementations

        public ThisComputerState State(Guid spaceId) => Current;

        public Task AddFolder(Guid spaceId)
        {
            Asked.Add($"add {spaceId}");
            Current = Paired ?? Current;
            Changed?.Invoke();
            return Task.CompletedTask;
        }

        public Task RemoveFolder(Guid spaceId, string folder) => Record($"remove {spaceId} {folder}");

        public Task SetAllowRoutines(Guid spaceId, bool allowed) => Record($"routines {spaceId} {allowed}");

        public Task SetAllowShared(Guid spaceId, bool allowed) => Record($"shared {spaceId} {allowed}");

        public Task StopSharing(Guid spaceId) => Record($"stop {spaceId}");

        public ThisScreenState Screen => Shown;

        public Task CheckScreen()
        {
            Checks++;
            return Task.CompletedTask;
        }

        public Task FixScreen(ScreenFix fix) => Record($"fix {fix}");

        public Task TestScreen() => Record("test");

        public Task SetAllowScreen(bool allowed) => Record($"screen {allowed}");

        public Task SetTakeOver(bool allowed) => Record($"take over {allowed}");

        public Task SetScreenFreedom(ScreenFreedom freedom, bool allowed) => Record($"freedom {freedom} {allowed}");

        public void PauseScreen() => Asked.Add("pause");

        public void ResumeScreen() => Asked.Add("resume");

        public void RemoveAllowedApp(string id) => Asked.Add($"remove app {id}");

        public void AnswerApp(Guid request, ScreenAppChoice? choice) => Asked.Add($"answer {request} {choice?.ToString() ?? "closed"}");

        #endregion

        #region Private Methods

        private Task Record(string asked)
        {
            Asked.Add(asked);
            return Task.CompletedTask;
        }

        #endregion
    }

    #endregion
}
