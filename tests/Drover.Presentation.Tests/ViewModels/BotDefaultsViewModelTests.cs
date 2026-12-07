namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The bot defaults screen against a stand-in server: what a member may change, what one save sends, how a save that
/// locks a default and "Apply to all bots" list the bots before they change them, and what happens when that list is out
/// of date. The native screen names every control.
/// </summary>
public sealed class BotDefaultsViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string path = $"/api/spaces/{SpaceId}/bot-defaults";

    private static readonly Guid connection = Guid.Parse("0196f1a0-0000-7000-8000-0000000000c1");

    private static readonly Guid alpha = Guid.Parse("0196f1a0-0000-7000-8000-0000000000a1");

    private static readonly Guid beta = Guid.Parse("0196f1a0-0000-7000-8000-0000000000b1");

    private static readonly BotDefaultsBody plain = new(null, null, false, true, null, "none", "off", false, true, null, null, null, true);

    private static readonly SpaceBotDefaultsResponse stored = new(plain, true, true);

    #endregion

    #region Public Methods

    [Fact]
    public async Task An_owner_sees_the_defaults_and_one_save_sends_every_choice()
    {
        Answer();
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        screen.State.Should().Be(ProjectScreenState.Ready);
        screen.CanManage.Should().BeTrue();
        screen.ModelChoices.Select(choice => choice.Label).Should().Equal(BotDefaultsViewModel.EachBotChooses, "Sample model");
        screen.NetworkChoices.Select(choice => choice.Value).Should().Equal("off", "open");
        screen.HasChanges.Should().BeFalse();

        var expected = plain with
        {
            ModelConnectionId = connection,
            Model = "sample-model",
            MemoryEnabled = true,
            MemoryChangeable = false,
            SandboxPolicy = "private",
            SandboxNetwork = "open",
            MaxSteps = 12,
            MaxTokens = 40_000,
            LimitsChangeable = false,
        };
        Server.Answer("PUT", path, stored with { Defaults = expected });
        Server.Answer("POST", $"{path}/preview", new BotDefaultsPreview(BotDefaultChoices.Lock, [], "f0"));
        screen.ChooseModel(BotDefaultsViewModel.ChoiceValue(connection, "sample-model"));
        screen.ChooseMemory(true);
        screen.MemoryChangeable(false);
        screen.ChooseSandbox("private");
        screen.ChooseNetwork("open");
        screen.ChooseMaxSteps("12");
        screen.ChooseMaxTokens("40,000");
        screen.LimitsChangeable(false);
        screen.ApplyHint.Should().Be(BotDefaultsViewModel.SaveFirst);
        screen.CanApply.Should().BeFalse("a default is applied only once it is saved");
        await screen.Save();

        Body<BotDefaultsBody>(Server.Sent("POST", $"{path}/preview").Single()).Should().Be(expected);
        Body<SetBotDefaultsRequest>(Server.Sent("PUT", path).Single()).Should().Be(new SetBotDefaultsRequest(expected));
        screen.Notice.Should().Be(BotDefaultsViewModel.Saved);
        screen.HasChanges.Should().BeFalse();
        screen.MaxSteps.Should().Be("12");
        screen.CanApply.Should().BeTrue();
    }

    [Fact]
    public async Task A_member_reads_the_defaults_and_cannot_change_or_apply_them()
    {
        Answer(role: "member");
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        screen.CanManage.Should().BeFalse();
        screen.ChooseMemory(true);
        await screen.Save();
        await screen.ListChanges(BotDefaultChoices.Memory);

        screen.Draft.MemoryEnabled.Should().BeFalse();
        screen.CanApply.Should().BeFalse();
        Server.Sent("PUT", path).Should().BeEmpty();
        Server.Sent("GET", $"{path}/apply/memory").Should().BeEmpty();
    }

    [Fact]
    public async Task A_limit_that_is_not_a_number_is_refused_before_anything_is_sent()
    {
        Answer();
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        screen.ChooseMaxSteps("many");
        await screen.Save();
        var many = screen.Problem;
        screen.ChooseMaxSteps("0");
        await screen.Save();
        var zeroSteps = screen.Problem;

        many.Should().Be(BotDefaultsViewModel.UnreadableLimit);
        zeroSteps.Should().Be(BotDefaultsViewModel.UnreadableLimit, "a run makes at least one model call");
        Server.Sent("PUT", path).Should().BeEmpty();
        Server.Sent("POST", $"{path}/preview").Should().BeEmpty();
    }

    [Fact]
    public async Task Zero_handoffs_is_a_limit_that_is_saved()
    {
        Answer();
        Server.Answer("POST", $"{path}/preview", new BotDefaultsPreview(BotDefaultChoices.Lock, [], "f0"));
        Server.Answer("PUT", path, stored with { Defaults = plain with { MaxDelegations = 0 } });
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        screen.ChooseMaxHandoffs("0");
        await screen.Save();

        Body<SetBotDefaultsRequest>(Server.Sent("PUT", path).Single()).Defaults.MaxDelegations.Should().Be(0);
        screen.MaxHandoffs.Should().Be("0");
    }

    [Fact]
    public async Task A_save_that_locks_a_default_lists_the_bots_it_brings_down_and_saves_only_when_confirmed()
    {
        Answer();
        var lowered = new BotDefaultsPreview(BotDefaultChoices.Lock, [new(alpha, "Alpha", "Remembers people", "Remembers nothing")], "f1");
        var locked = plain with { MemoryChangeable = false };
        Server.Answer("POST", $"{path}/preview", lowered);
        Server.Answer("PUT", path, stored with { Defaults = locked });
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        screen.MemoryChangeable(false);
        await screen.Save();

        screen.Preview.Should().BeEquivalentTo(lowered);
        screen.ConfirmWords.Should().Be("Save and change 1 bot");
        Server.Sent("PUT", path).Should().BeEmpty("nothing is saved before the person sees which bots change");

        await screen.Apply();

        Body<SetBotDefaultsRequest>(Server.Sent("PUT", path).Single()).Should().Be(new SetBotDefaultsRequest(locked, "f1"));
        Server.Sent("POST", $"{path}/apply").Should().BeEmpty();
        screen.Preview.Should().BeNull();
        screen.Notice.Should().Be(BotDefaultsViewModel.SavedLowering(1));
        screen.HasChanges.Should().BeFalse();
    }

    [Fact]
    public async Task A_lock_list_the_bots_outgrew_is_read_again_and_nothing_is_saved()
    {
        Answer();
        var first = new BotDefaultsPreview(BotDefaultChoices.Lock, [new(alpha, "Alpha", "Remembers people", "Remembers nothing")], "f1");
        var now = new BotDefaultsPreview(BotDefaultChoices.Lock, [new(alpha, "Alpha", "Remembers people", "Remembers nothing"), new(beta, "Beta", "Remembers people", "Remembers nothing")], "f2");
        Server.AnswerInTurn("POST", $"{path}/preview", first, now);
        Server.Refuse("PUT", path, HttpStatusCode.Conflict, "The bots changed.");
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        screen.MemoryChangeable(false);
        await screen.Save();
        await screen.Apply();

        screen.Preview.Should().BeEquivalentTo(now);
        screen.PreviewNote.Should().Be(BotDefaultsViewModel.LockListChangedNote);
        screen.ConfirmWords.Should().Be("Save and change 2 bots");
        screen.HasChanges.Should().BeTrue("the draft is kept for the person to confirm again");
        screen.Notice.Should().BeNull();
    }

    [Fact]
    public async Task Changing_a_choice_while_the_lock_list_is_open_closes_it()
    {
        Answer();
        Server.Answer("POST", $"{path}/preview", new BotDefaultsPreview(BotDefaultChoices.Lock, [new(alpha, "Alpha", "Remembers people", "Remembers nothing")], "f1"));
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        screen.MemoryChangeable(false);
        await screen.Save();
        screen.ChooseMaxSteps("5");
        await screen.Apply();

        screen.Preview.Should().BeNull("the list was for other choices");
        Server.Sent("PUT", path).Should().BeEmpty();
    }

    [Fact]
    public async Task Apply_to_all_bots_shows_each_bot_and_changes_them_only_when_confirmed()
    {
        Answer();
        var listed = new BotDefaultsPreview("memory", [new(alpha, "Alpha", "Remembers nothing", "Remembers people"), new(beta, "Beta", "Remembers nothing", "Remembers people")], "f1");
        Server.Answer("GET", $"{path}/apply/memory", listed);
        Server.Answer("POST", $"{path}/apply", listed.Changes);
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        await screen.ListChanges(BotDefaultChoices.Memory);

        screen.Preview.Should().BeEquivalentTo(listed);
        screen.ConfirmWords.Should().Be("Change 2 bots");
        Server.Sent("POST", $"{path}/apply").Should().BeEmpty("listing changes nothing");
        BotDefaultChoices.Now(listed.Changes[0]).Should().Be("Now: Remembers nothing");
        BotDefaultChoices.After(listed.Changes[0]).Should().Be("Becomes: Remembers people");

        await screen.Apply();

        Body<ApplyBotDefaultsRequest>(Server.Sent("POST", $"{path}/apply").Single()).Should().Be(new ApplyBotDefaultsRequest("memory", "f1"));
        screen.Preview.Should().BeNull();
        screen.Notice.Should().Be(BotDefaultsViewModel.Applied("memory", 2));
    }

    [Fact]
    public async Task Cancel_closes_the_list_and_changes_nothing()
    {
        Answer();
        Server.Answer("GET", $"{path}/apply/limits", new BotDefaultsPreview("limits", [new(alpha, "Alpha", "The space's limits", "4 model calls")], "f1"));
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        await screen.ListChanges(BotDefaultChoices.Limits);
        screen.CancelApply();
        await screen.Apply();

        screen.Preview.Should().BeNull();
        Server.Sent("POST", $"{path}/apply").Should().BeEmpty();
    }

    [Fact]
    public async Task A_list_the_bots_outgrew_is_read_again_and_nothing_changes_until_the_person_confirms_the_new_one()
    {
        Answer();
        var first = new BotDefaultsPreview("limits", [new(alpha, "Alpha", "The space's limits", "4 model calls")], "f1");
        var now = new BotDefaultsPreview("limits", [new(alpha, "Alpha", "The space's limits", "4 model calls"), new(beta, "Beta", "30 model calls", "4 model calls")], "f2");
        Server.AnswerInTurn("GET", $"{path}/apply/limits", first, now);
        Server.Refuse("POST", $"{path}/apply", HttpStatusCode.Conflict, "The bots changed.");
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        await screen.ListChanges(BotDefaultChoices.Limits);
        await screen.Apply();

        screen.Preview.Should().BeEquivalentTo(now);
        screen.PreviewNote.Should().Be(BotDefaultsViewModel.ListChangedNote);
        screen.ConfirmWords.Should().Be("Change 2 bots");
        screen.Notice.Should().BeNull();
    }

    [Fact]
    public async Task A_list_with_no_bot_to_change_says_so_and_has_nothing_to_confirm()
    {
        Answer();
        Server.Answer("GET", $"{path}/apply/voice", new BotDefaultsPreview("voice", [], "f0"));
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        await screen.ListChanges(BotDefaultChoices.Voice);
        await screen.Apply();

        screen.Preview!.Changes.Should().BeEmpty();
        screen.EmptyListWords.Should().Be(BotDefaultsViewModel.NothingToChange);
        Server.Sent("POST", $"{path}/apply").Should().BeEmpty();
        BotDefaultsViewModel.NothingToChange.Should().Contain("Nothing would change");
    }

    [Fact]
    public async Task An_empty_model_list_with_no_default_model_says_no_default_model_is_set()
    {
        Answer();
        Server.Answer("GET", $"{path}/apply/model", new BotDefaultsPreview("model", [], "f0"));
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        await screen.ListChanges(BotDefaultChoices.Model);

        screen.EmptyListWords.Should().Be(BotDefaultsViewModel.NoDefaultModel);
        BotDefaultsViewModel.NoDefaultModel.Should().StartWith("No default model is set");
    }

    [Fact]
    public async Task A_server_that_keeps_sandboxes_offline_offers_no_open_network()
    {
        Answer();
        Server.Answer("GET", path, stored with { OpenNetworkAllowed = false, DesktopAllowed = false });
        var screen = Make<BotDefaultsViewModel>();
        await screen.Open();

        screen.NetworkChoices.Select(choice => choice.Value).Should().Equal("off");
        screen.DesktopAllowed.Should().BeFalse();
    }

    [Fact]
    public async Task A_failed_load_says_so()
    {
        SignedIn();
        Server.Refuse("GET", path, HttpStatusCode.InternalServerError, "Sample failure.");
        var screen = Make<BotDefaultsViewModel>();

        await screen.Open();

        screen.State.Should().Be(ProjectScreenState.Failed);
        screen.LoadProblem.Should().NotBeNullOrEmpty();
    }

    [Fact]
    public void The_native_screens_name_every_control_and_the_account_menu_opens_the_page()
    {
        var page = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/BotDefaults/BotDefaultsPage.cs").Text;
        var mark = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Bots/Parts/SpaceDefaultMark.cs").Text;
        var menu = Repository.NativeFiles(".cs").Single(file => file.Path == "Session/AccountMenu.cs").Text;

        page.Should().Contain("BotDefaultsViewModel.ModelLabel").And.Contain("BotDefaultsViewModel.MemoryLabel")
            .And.Contain("BotDefaultsViewModel.SandboxLabel").And.Contain("BotDefaultsViewModel.ChangeableLabel")
            .And.Contain("BotDefaultsViewModel.ApplyLabel").And.Contain("BotDefaultsViewModel.SaveLabel");
        mark.Should().Contain("BotDefaultChoices.UseDefaultLabel");
        menu.Should().Contain("Addresses.BotDefaults");
    }

    #endregion

    #region Private Methods

    private void Answer(string role = "owner")
    {
        Server.Answer("GET", "/api/session", Person with { Spaces = [Person.Spaces[0] with { Role = role }] });
        Server.Answer("GET", path, stored);
        Server.Answer("GET", $"/api/spaces/{SpaceId}/model-connections", new[] { new ModelConnectionSummary(connection, "Sample connection", "sample", null, true, "ready", null, [], null, null) });
        Server.Answer("GET", $"/api/spaces/{SpaceId}/models", new ModelChoices([new ConversationModelOption("sample-model", "Sample model", connection)], []));
        Server.Answer("GET", $"/api/spaces/{SpaceId}/voice/options", HttpStatusCode.NotFound);
    }

    private static T Body<T>(string json) => JsonSerializer.Deserialize<T>(json, JsonSerializerOptions.Web)!;

    #endregion
}
