namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The instructions screen against a stand-in server: what a member may change, what one save sends, how a preset
/// fills the style, how blocks move, and how a refusal is shown. The native screen's fields carry the shared limits
/// and every control has a name. Every block and style here is a sample.
/// </summary>
public sealed class InstructionsViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string path = $"/api/spaces/{SpaceId}/instructions";

    private const string StylePath = "/api/account/style";

    private static readonly Guid rulesId = Guid.Parse("0196f1a0-0000-7000-8000-000000000021");

    private static readonly Guid draftId = Guid.Parse("0196f1a0-0000-7000-8000-000000000022");

    private static readonly SpaceInstructionsResponse stored = new(
        [new(rulesId, "House rules", "Sample house rule."), new(draftId, "Draft", "Sample draft.", Enabled: false)],
        "Sample default style.");

    #endregion

    #region Public Methods

    [Fact]
    public async Task An_owner_sees_the_space_blocks_and_their_own_style_ready_to_edit()
    {
        Answer();
        var screen = Make<InstructionsViewModel>();

        await screen.Open();

        screen.State.Should().Be(ProjectScreenState.Ready);
        screen.CanManage.Should().BeTrue();
        screen.Style.Should().Be("Sample style.");
        screen.DefaultStyle.Should().Be("Sample default style.");
        screen.Blocks.Select(block => (block.Id, block.Name, block.Enabled)).Should().Equal((rulesId, "House rules", true), (draftId, "Draft", false));
        screen.HasChanges.Should().BeFalse();
        screen.TotalNote.Should().Contain($"{FieldLimits.SpaceInstructions} characters").And.Contain($"{FieldLimits.InstructionBlocks} blocks");
    }

    [Fact]
    public async Task A_member_changes_only_their_own_style()
    {
        Answer(role: "member");
        Server.Answer("PUT", StylePath, HttpStatusCode.NoContent);
        var screen = Make<InstructionsViewModel>();
        await screen.Open();

        screen.CanManage.Should().BeFalse();
        screen.CanAddBlock.Should().BeFalse();
        screen.AddBlock();
        screen.RemoveBlock(screen.Blocks[0].Key);
        screen.EditBlock(screen.Blocks[0].Key, block => block.Name = "Changed");
        screen.UpdateDefaultStyle("Changed by a member.");
        screen.UpdateStyle("Sample member style.");
        await screen.Save();

        screen.Blocks.Should().HaveCount(2);
        screen.Blocks[0].Name.Should().Be("House rules");
        Server.Sent("PUT", path).Should().BeEmpty("a member's save never sends the space's instructions");
        Body<OutputStyleSetting>(Server.Sent("PUT", StylePath).Single()).Text.Should().Be("Sample member style.");
        screen.Notice.Should().Be(InstructionsViewModel.Saved);
    }

    [Fact]
    public async Task A_preset_fills_the_style_and_clearing_sends_an_empty_style()
    {
        Answer();
        Server.Answer("PUT", StylePath, HttpStatusCode.NoContent);
        var screen = Make<InstructionsViewModel>();
        await screen.Open();

        screen.StartFrom("Step by step");
        screen.Style.Should().Be(OutputStylePresets.All.Single(preset => preset.Name == "Step by step").Text);
        screen.ClearStyle();
        await screen.Save();

        InstructionsViewModel.Presets.Select(preset => preset.Name).Should().Equal("Brief", "Plain language", "Step by step");
        Body<OutputStyleSetting>(Server.Sent("PUT", StylePath).Single()).Text.Should().BeEmpty();
        Server.Sent("PUT", path).Should().BeEmpty("only the style changed");
    }

    [Fact]
    public async Task An_admin_adds_moves_and_removes_blocks_and_one_save_sends_them_in_order()
    {
        Answer(role: "admin");
        var screen = Make<InstructionsViewModel>();
        await screen.Open();
        Server.Answer("PUT", path, new SpaceInstructionsResponse([new(Guid.NewGuid(), "Tone", "Sample tone."), stored.Blocks[0]], string.Empty));

        screen.AddBlock();
        var added = screen.Blocks[^1];
        screen.EditBlock(added.Key, block => (block.Name, block.Text) = ("Tone", "Sample tone."));
        screen.MoveBlock(added.Key, -1);
        screen.MoveBlock(added.Key, -1);
        screen.MoveBlock(added.Key, -1);
        screen.RemoveBlock(screen.Blocks.Single(block => block.Id == draftId).Key);
        screen.UpdateDefaultStyle(string.Empty);
        await screen.Save();

        var sent = Body<SetSpaceInstructionsRequest>(Server.Sent("PUT", path).Single());
        sent.Blocks!.Select(block => (block.Id, block.Name)).Should().Equal((null, "Tone"), (rulesId, "House rules"));
        sent.DefaultStyle.Should().BeEmpty();
        Server.Sent("PUT", StylePath).Should().BeEmpty("the style did not change");
        screen.Blocks.Select(block => block.Name).Should().Equal("Tone", "House rules");
        screen.HasChanges.Should().BeFalse();
        InstructionsViewModel.MoveUpLabel(screen.Blocks[0]).Should().Be("Move Tone up");
        InstructionsViewModel.RemoveLabel(new InstructionBlockDraft()).Should().Be("Remove the new block");
    }

    [Fact]
    public async Task A_block_without_a_name_is_not_sent_and_a_refusal_is_shown_in_the_servers_words()
    {
        Answer();
        var screen = Make<InstructionsViewModel>();
        await screen.Open();
        screen.AddBlock();
        await screen.Save();

        screen.Problem.Should().Be(InstructionsViewModel.NeedsName);
        Server.Sent("PUT", path).Should().BeEmpty();

        Server.Refuse("PUT", path, HttpStatusCode.BadRequest, "Keep each block under 8000 characters. \"Long\" is longer.");
        screen.EditBlock(screen.Blocks[^1].Key, block => (block.Name, block.Text) = ("Long", "Sample."));
        await screen.Save();

        screen.Problem.Should().Contain("8000 characters");
        screen.HasChanges.Should().BeTrue("a refused save keeps what the person wrote");
    }

    [Fact]
    public async Task A_failed_load_says_so_and_offers_to_try_again()
    {
        SignedIn();
        Server.Refuse("GET", path, HttpStatusCode.InternalServerError, "Sample failure.");
        var screen = Make<InstructionsViewModel>();

        await screen.Open();

        screen.State.Should().Be(ProjectScreenState.Failed);
        screen.LoadProblem.Should().NotBeNullOrEmpty();
    }

    [Fact]
    public void The_native_screen_uses_the_shared_limits_and_names_every_control()
    {
        var page = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Instructions/InstructionsPage.cs").Text;
        var row = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Instructions/InstructionBlockRow.cs").Text;
        var editor = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Bots/Parts/SpaceAddsView.cs").Text;

        page.Should().Contain("MaxLength = FieldLimits.OutputStyle").And.Contain("FieldLimits.SpaceInstructions").And.Contain("FieldLimits.InstructionBlocks");
        row.Should().Contain("MaxLength = FieldLimits.InstructionBlockName").And.Contain("MaxLength = FieldLimits.InstructionBlock }");
        row.Should().Contain("up.Label = InstructionsViewModel.MoveUpLabel(block)")
            .And.Contain("down.Label = InstructionsViewModel.MoveDownLabel(block)")
            .And.Contain("remove.Label = InstructionsViewModel.RemoveLabel(block)");
        row.Should().Contain("Label = InstructionsViewModel.BlockOnLabel");
        editor.Should().Contain("Label = BotEditorViewModel.IgnoreSpaceLabel").And.Contain("Address = Addresses.Instructions");
        InstructionsViewModel.Job.Should().Contain("its own instructions first, then its project's, then the space's, then your style");
        InstructionsViewModel.GrantsNothing.Should().Contain("change no tool, rule or limit");
    }

    [Fact]
    public void A_runs_activity_names_the_added_blocks_and_whose_style_and_never_their_words()
    {
        var at = DateTimeOffset.Parse("2026-01-02T03:04:05Z");
        var both = new RunMoment(Guid.NewGuid(), Guid.NewGuid(), RunMomentKind.Instructions, at) { Text = "House rules, Tone", Outcome = InstructionsApplied.PersonStyle };
        var styleOnly = both with { Text = null, Outcome = InstructionsApplied.SpaceStyle };
        var detail = new RunMomentDetailViewModel { Moment = both };

        RunTimelines.AddedSummary(both).Should().Be("House rules, Tone; the person's own style");
        RunTimelines.AddedSummary(styleOnly).Should().Be("the space's default style");
        detail.InstructionBlocks.Should().Be("The space's instructions: House rules, Tone.");
        detail.InstructionStyle.Should().Be("It was asked to write in the person's own style.");
        new RunMomentDetailViewModel { Moment = styleOnly with { Outcome = null } }.InstructionStyle.Should().BeNull();
        RunMomentDetailViewModel.InstructionsNote.Should().Contain("change no tool, rule or limit");
    }

    #endregion

    #region Private Methods

    private void Answer(string role = "owner")
    {
        Server.Answer("GET", "/api/session", Person with { Spaces = [Person.Spaces[0] with { Role = role }] });
        Server.Answer("GET", path, stored);
        Server.Answer("GET", StylePath, new OutputStyleSetting("Sample style."));
    }

    private static T Body<T>(string json) => JsonSerializer.Deserialize<T>(json, JsonSerializerOptions.Web)!;

    #endregion
}
