namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The approvals screen against a stand-in server: what a member may change, what one save sends, what each level is
/// said to mean, and how a server that allows fewer levels is shown. The native screen names every control.
/// </summary>
public sealed class ApprovalsViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string path = $"/api/spaces/{SpaceId}/approvals";

    private static readonly SpaceApprovalsResponse stored = new("writes", false, ["writes", "risky", "never"], "writes");

    #endregion

    #region Public Methods

    [Fact]
    public async Task An_owner_sees_the_level_and_one_save_sends_the_level_and_the_lock()
    {
        Answer();
        Server.Answer("PUT", path, new SpaceApprovalsResponse("never", true, stored.Available, "never"));
        var screen = Make<ApprovalsViewModel>();
        await screen.Open();

        screen.State.Should().Be(ProjectScreenState.Ready);
        screen.CanManage.Should().BeTrue();
        screen.Choices.Select(choice => choice.Label).Should().Equal("Ask before anything that writes", "Ask before risky actions", "Never ask");
        screen.About.Should().Be(ApprovalWords.About("writes"));
        screen.ServerNote.Should().BeNull();
        screen.HasChanges.Should().BeFalse();

        screen.Choose("never");
        screen.Lock(true);
        screen.About.Should().Contain("Rules that block or ask still apply");
        await screen.Save();

        var sent = Body<SetSpaceApprovalsRequest>(Server.Sent("PUT", path).Single());
        sent.Should().Be(new SetSpaceApprovalsRequest("never", true));
        screen.Notice.Should().Be(ApprovalsViewModel.Saved);
        screen.HasChanges.Should().BeFalse();
    }

    [Fact]
    public async Task A_member_reads_the_level_and_cannot_change_it()
    {
        Answer(role: "member");
        var screen = Make<ApprovalsViewModel>();
        await screen.Open();

        screen.CanManage.Should().BeFalse();
        screen.Choose("never");
        screen.Lock(true);
        await screen.Save();

        screen.Level.Should().Be("writes");
        screen.Locked.Should().BeFalse();
        Server.Sent("PUT", path).Should().BeEmpty();
    }

    [Fact]
    public async Task A_server_that_allows_fewer_levels_offers_only_those_and_says_why()
    {
        SignedIn();
        Server.Answer("GET", path, new SpaceApprovalsResponse("never", false, ["writes"], "writes"));
        var screen = Make<ApprovalsViewModel>();
        await screen.Open();

        screen.Choices.Select(choice => choice.Value).Should().Equal("writes");
        screen.Level.Should().Be("writes", "a level the server no longer allows is shown as the one in force");
        screen.ServerNote.Should().NotBeNullOrEmpty();
        screen.Choose("never");
        screen.Level.Should().Be("writes");
    }

    [Fact]
    public async Task A_refused_save_is_shown_in_the_servers_words_and_keeps_the_choice()
    {
        Answer();
        Server.Refuse("PUT", path, HttpStatusCode.BadRequest, "This server does not let bots ask less than \"Ask before anything that writes\".");
        var screen = Make<ApprovalsViewModel>();
        await screen.Open();

        screen.Choose("risky");
        await screen.Save();

        screen.Problem.Should().Contain("does not let bots ask less");
        screen.HasChanges.Should().BeTrue();
    }

    [Fact]
    public async Task A_failed_load_says_so()
    {
        SignedIn();
        Server.Refuse("GET", path, HttpStatusCode.InternalServerError, "Sample failure.");
        var screen = Make<ApprovalsViewModel>();

        await screen.Open();

        screen.State.Should().Be(ProjectScreenState.Failed);
        screen.LoadProblem.Should().NotBeNullOrEmpty();
    }

    [Fact]
    public void The_native_screens_name_every_control_and_link_the_bot_editor_to_the_page()
    {
        var page = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Approvals/ApprovalsPage.cs").Text;
        var tools = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Bots/Parts/ToolsSectionView.cs").Text;

        page.Should().Contain("ApprovalsViewModel.LevelLabel").And.Contain("ApprovalsViewModel.LockLabel").And.Contain("ApprovalsViewModel.SaveLabel");
        tools.Should().Contain("BotEditorViewModel.ApprovalLevelLabel").And.Contain("Addresses.Approvals")
            .And.Contain("ToolsSectionViewModel.SearchLabel").And.Contain("PermissionSearch");
        ApprovalsViewModel.Unchanged.Should().Contain("no rule changes");
    }

    #endregion

    #region Private Methods

    private void Answer(string role = "owner")
    {
        Server.Answer("GET", "/api/session", Person with { Spaces = [Person.Spaces[0] with { Role = role }] });
        Server.Answer("GET", path, stored);
    }

    private static T Body<T>(string json) => JsonSerializer.Deserialize<T>(json, JsonSerializerOptions.Web)!;

    #endregion
}
