namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The Computers screen against a fake server: empty, loading, failed with retry, pairing with the command built from
/// the signed-in origin and both sentences, code expiry, connected and last-seen wording, routines and shared
/// conversation allowances, removal, and accessible names. Every computer, folder, and code here is a sample.
/// </summary>
public sealed class ComputersViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string connectors = $"/api/spaces/{SpaceId}/connectors";

    private static readonly Guid laptopId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c1");

    private static readonly Guid desktopId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c2");

    private static readonly Guid workstationId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c3");

    private static readonly Guid studioId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c4");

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

    #region Private Methods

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
        bool allowShared = false) =>
        new(
            id,
            name,
            "macos",
            "1.0.0",
            folders ?? [new("site", "~/projects/site")],
            [],
            allowRoutines,
            allowShared,
            connected,
            lastSeenAt,
            now.AddDays(-1));

    #endregion

    #region Nested Types

    /// <summary>A desktop's own computer, which records what the screen asked of it.</summary>
    private sealed class FakeThisComputer : IThisComputer
    {
        #region Properties

        public event Action? Changed;

        public ThisComputerState Current { get; set; } = ThisComputerState.NotShared;

        public ThisComputerState? Paired { get; set; }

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
