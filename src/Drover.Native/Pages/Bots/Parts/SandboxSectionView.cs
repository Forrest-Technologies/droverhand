namespace Drover.Native.Pages;

/// <summary>
/// The Sandbox section of the bot editor: whether the bot has a place to run code and keep files, and who shares it.
/// </summary>
public sealed class SandboxSectionView : EditorPart
{
    #region Private Fields

    private readonly SpaceDefaultMark defaultMark;

    private readonly StatusNote provider = new();

    private readonly FlowPanel live = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly Badge liveState = new() { Wraps = true };

    private readonly TextBlock lastUsed = Styles.Text(null, "DvTextCaption");

    private readonly Link openSandbox = new() { Text = SandboxSectionViewModel.OpenSandbox };

    private readonly FlowPanel git = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly TextBlock gitWords = BotParts.Hint();

    private readonly Link manageGit = new() { Text = SandboxSectionViewModel.ManageGit, Address = SandboxSectionViewModel.GitAddress };

    private readonly Select policy;

    private readonly TextBlock meaning = BotParts.Hint();

    private readonly TextBlock noOtherBots = BotParts.Hint(SandboxSectionViewModel.NoOtherBots);

    private readonly NamedGroup share = new(SandboxSectionViewModel.ShareLegend, "DvSpace3");

    private readonly StackPanel shareBoxes = new();

    private readonly StackPanel settings = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly SegmentedControl network;

    private readonly TextBlock noOpenNetwork = BotParts.Hint(SandboxSectionViewModel.NoOpenNetwork);

    private readonly TextBlock openNetworkWarning = BotParts.Hint(SandboxSectionViewModel.OpenNetworkWarning);

    private readonly TextArea hosts;

    private readonly Field idle;

    private readonly StackPanel desktopOptions;

    private readonly Switch desktop;

    private readonly TextBlock desktopHint = BotParts.Hint(SandboxSectionViewModel.DesktopHint);

    private readonly StackPanel readBy;

    private readonly TextBlock readByWords = BotParts.Hint();

    private readonly TextBlock noDesktop = BotParts.Hint(SandboxSectionViewModel.NoDesktop);

    private readonly NamedGroup sandboxGrant;

    private readonly TextBlock sandboxGrantWords = BotParts.Hint();

    private readonly Button sandboxGrantAction = new();

    private readonly NamedGroup screenGrant;

    private readonly TextBlock screenGrantWords = BotParts.Hint();

    private readonly Button screenGrantAction = new();

    private readonly StackPanel cannotSee;

    private readonly Dictionary<Guid, CheckItem> boxes = [];

    #endregion

    #region Constructors

    public SandboxSectionView(BotEditorViewModel editor)
        : base(editor)
    {
        defaultMark = new SpaceDefaultMark(editor, BotDefaultChoices.Sandbox);
        Parts.Add(defaultMark);
        var part = editor.SandboxPart;
        openSandbox.FontSize = manageGit.FontSize = Tokens.Number("DvText13");
        lastUsed.VerticalAlignment = VerticalAlignment.Center;
        lastUsed.TextWrapping = TextWrapping.Wrap;
        openSandbox.MinHeight = Targets.Minimum;
        live.Children.Add(liveState);
        live.Children.Add(lastUsed);
        live.Children.Add(openSandbox);
        gitWords.VerticalAlignment = VerticalAlignment.Center;
        gitWords.TextWrapping = TextWrapping.Wrap;
        manageGit.MinHeight = Targets.Minimum;
        AutomationProperties.SetName(manageGit, SandboxSectionViewModel.ManageGitName);
        git.Children.Add(gitWords);
        git.Children.Add(manageGit);
        policy = new Select { Label = SandboxSectionViewModel.PolicyLabel }.OnChanged(Quiet, value => Editor.Edit(draft => draft.SandboxPolicy = value));
        var legend = BotParts.ChoiceLabel(SandboxSectionViewModel.ShareLegend);
        share.Children.Add(legend);
        share.Children.Add(shareBoxes);
        network = new SegmentedControl { Label = SandboxSectionViewModel.NetworkLabel }.OnChanged(Quiet, value => Editor.Edit(draft => draft.Network = value));
        hosts = new TextArea { Label = SandboxSectionViewModel.HostsLabel, Machine = true, Rows = 3, Hint = SandboxSectionViewModel.HostsHint }
            .OnChanged(Quiet, value => Editor.Edit(draft => draft.AllowedHosts = value));
        idle = DraftField(SandboxSectionViewModel.IdleLabel, (draft, value) => draft.IdleTimeoutMinutes = value);
        desktop = new Switch { Label = SandboxSectionViewModel.DesktopLabel }.OnChanged(Quiet, on => Editor.Edit(draft => draft.Desktop = on));
        readBy = BotParts.Column("DvSpace2", readByWords, OpenSection(SandboxSectionViewModel.OpenModel, BotEditorViewModel.ModelSection));
        sandboxGrantAction.HorizontalAlignment = screenGrantAction.HorizontalAlignment = HorizontalAlignment.Left;
        sandboxGrantAction.Click += (_, _) => Act(part.SandboxStanding, part.AllowSandboxTools);
        screenGrantAction.Click += (_, _) => Act(part.ScreenStanding, part.AllowScreenTools);
        sandboxGrant = new NamedGroup(SandboxSectionViewModel.SandboxGroupName, "DvSpace2", sandboxGrantWords, sandboxGrantAction);
        screenGrant = new NamedGroup(SandboxSectionViewModel.ScreenGroupName, "DvSpace2", screenGrantWords, screenGrantAction, BotParts.Hint(SandboxSectionViewModel.TakeOver));
        cannotSee = BotParts.Column(
            "DvSpace2",
            new StatusNote { Text = SandboxSectionViewModel.CannotSee },
            OpenSection(SandboxSectionViewModel.OpenModel, BotEditorViewModel.ModelSection));

        var access = BotParts.Column("DvSpace1", BotParts.ChoiceLabel(SandboxSectionViewModel.NetworkWord), network, noOpenNetwork, openNetworkWarning, hosts);
        desktopOptions = BotParts.Column("DvSpace1", desktop, desktopHint);
        var choices = new PairPanel { Children = { access, idle } };
        foreach (var child in new UIElement[]
        {
            choices, desktopOptions, readBy, noDesktop, sandboxGrant, screenGrant, cannotSee,
        })
        {
            settings.Children.Add(child);
        }

        foreach (var child in new UIElement[] { provider, live, git, BotParts.Column("DvSpace1", policy, meaning), noOtherBots, share, settings })
        {
            Parts.Add(child);
        }
    }

    #endregion

    #region Private Methods

    protected override void Update()
    {
        defaultMark.Show(Editor.FollowsDefault(BotDefaultChoices.Sandbox));
        var part = Editor.SandboxPart;
        provider.Show(part.ProviderNote);
        var status = part.Live;
        live.Shown(status is not null);
        if (status is { } current)
        {
            liveState.Text = current.State;
            liveState.Kind = current.Kind;
            lastUsed.Shown(current.LastUsed is not null).Show(current.LastUsed);
            openSandbox.Address = part.SandboxAddress;
        }

        git.Shown(part.GitLine is not null);
        gitWords.Show(part.GitLine);
        manageGit.Shown(part.ManagesGit);
        policy.Show(SandboxSectionViewModel.Policies, Draft.SandboxPolicy);
        meaning.Show(part.Meaning);
        noOtherBots.Shown(part.SharingShown && part.OtherBots.Count == 0);
        share.Shown(part.SharingShown && part.OtherBots.Count > 0);
        ShowSharing(part);
        settings.Shown(part.SettingsShown);
        network.Show(part.Networks, Draft.Network);
        noOpenNetwork.Shown(part.NoOpenNetworkShown);
        openNetworkWarning.Shown(part.OpenNetworkWarningShown);
        hosts.Shown(part.HostsShown).Show(Draft.AllowedHosts);
        idle.Placeholder = part.IdlePlaceholder;
        idle.Show(Draft.IdleTimeoutMinutes);
        desktopOptions.Shown(part.DesktopShown);
        desktop.Show(Draft.Desktop);
        readBy.Shown(part.ReadByShown);

        if (part.ReadByShown)
        {
            readByWords.Show(part.ReadBy);
        }

        noDesktop.Shown(part.NoDesktopShown);
        sandboxGrant.Shown(part.SandboxGrantShown);
        sandboxGrantWords.Show(part.SandboxGrantWords);
        var sameLink = part.ScreenGrantShown && part.ScreenGrantAction == SandboxSectionViewModel.OpenTools
            && part.SandboxGrantAction == part.ScreenGrantAction;
        ShowAction(sandboxGrantAction, sameLink ? null : part.SandboxGrantAction);
        screenGrant.Shown(part.ScreenGrantShown);
        screenGrantWords.Show(part.ScreenGrantWords);
        ShowAction(screenGrantAction, part.ScreenGrantAction);
        cannotSee.Shown(part.CannotSeeShown);
    }

    private void ShowSharing(SandboxSectionViewModel part)
    {
        List<UIElement> shown = [];

        foreach (var bot in part.OtherBots)
        {
            if (!boxes.TryGetValue(bot.Id, out var box))
            {
                box = new CheckItem(bot.Name);
                box.Changed += shared => part.Share(bot.Id, shared);
                boxes[bot.Id] = box;
            }

            box.Show(part.SharesWith(bot.Id));
            shown.Add(box);
        }

        if (!shareBoxes.Children.SequenceEqual(shown))
        {
            shareBoxes.Fill(shown);
        }
    }

    private static void ShowAction(Button button, string? label)
    {
        button.Shown(label is not null);
        button.Content = label;
    }

    private void Act(ToolStanding standing, Action allow)
    {
        if (SandboxSectionViewModel.Allows(standing))
        {
            allow();
        }
        else
        {
            Editor.Toggle(BotEditorViewModel.ToolsSection, true);
        }
    }

    private Button OpenSection(string label, string section) => BotParts.Action(label, () => Editor.Toggle(section, true));

    #endregion
}
