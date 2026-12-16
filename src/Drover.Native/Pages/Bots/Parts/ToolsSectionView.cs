namespace Drover.Native.Pages;

/// <summary>The Tools section of the bot editor: every tool of the space, each off, ask, or allow for this bot.</summary>
public sealed class ToolsSectionView : EditorPart
{
    #region Private Fields

    private readonly StatusNote cannotCall = new() { Text = ToolsSectionViewModel.CannotCallTools };

    private readonly TextBlock loading = BotParts.Hint(ToolsSectionViewModel.LoadingTools);

    private readonly TextBlock hint = BotParts.Hint(ToolsSectionViewModel.Hint);

    private readonly SearchBox search = new() { Label = ToolsSectionViewModel.SearchLabel, Id = "PermissionSearch" };

    private readonly TextBlock noMatches = BotParts.Hint();

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly HiddenStatus announcement = new();

    private readonly StackPanel groups = new();

    private readonly StackPanel noConnections;

    private readonly Dictionary<string, OpenableGroup> groupViews = [];

    private readonly Dictionary<Guid, ToolRowView> rows = [];

    private readonly Dictionary<string, TextBlock> emptyHints = [];

    private readonly Dictionary<string, QuickGrantRow> quickRows = [];

    private readonly Select approvals;

    private readonly TextBlock approvalAbout = BotParts.Hint();

    private readonly Dictionary<string, bool> openBeforeSearch = [];

    private bool searching;

    #endregion

    #region Constructors

    public ToolsSectionView(BotEditorViewModel editor)
        : base(editor)
    {
        AutomationProperties.SetLiveSetting(loading, AutomationLiveSetting.Polite);
        var add = new Link { Text = ToolsSectionViewModel.AddToolServer, Address = ToolsSectionViewModel.ToolServersAddress, FontSize = Tokens.Number("DvText13") };
        var line = new FlowPanel { Gap = Tokens.Number("DvSpace1") };
        line.Children.Add(BotParts.Hint(ToolsSectionViewModel.NoConnectionsBefore));
        line.Children.Add(add);
        line.Children.Add(BotParts.Hint(ToolsSectionViewModel.NoConnectionsAfter));
        noConnections = BotParts.Column("DvSpace1", line);
        approvals = new Select { Label = BotEditorViewModel.ApprovalLevelLabel }
            .OnChanged(Quiet, value => Editor.Edit(draft => draft.ApprovalLevel = value));
        AutomationProperties.SetAutomationId(approvals, "BotApprovalLevel");
        var allBots = new Link { Text = BotEditorViewModel.ApprovalLink, Address = Addresses.Approvals, FontSize = Tokens.Number("DvText13") };
        AutomationProperties.SetAutomationId(allBots, "ChangeSpaceApprovals");
        Parts.Add(BotParts.Column("DvSpace1", approvals, approvalAbout, allBots));

        search.ValueChanged += (_, _) =>
        {
            if (!Showing)
            {
                Editor.ToolsPart.Search(search.Value);
            }
        };

        foreach (var child in new UIElement[] { cannotCall, loading, hint, search, problem, noMatches, groups, noConnections })
        {
            Parts.Add(child);
        }

        Beside(announcement);
    }

    #endregion

    #region Private Methods

    protected override void Update()
    {
        approvals.Show(Editor.ApprovalChoices, Draft.ApprovalLevel);
        approvalAbout.Show(Editor.ApprovalAbout);
        var part = Editor.ToolsPart;
        var listed = part.ModelCallsTools && !part.Loading;
        cannotCall.Shown(!part.ModelCallsTools);
        loading.Shown(part.ModelCallsTools && part.Loading);

        foreach (var shown in new UIElement[] { hint, problem, groups })
        {
            shown.Shown(listed);
        }

        var shownGroups = listed ? part.Groups : [];
        noConnections.Shown(listed && !part.Searching && part.NoConnectionsShown);
        search.Shown(listed);
        noMatches.Shown(listed && part.Searching && shownGroups.Count == 0);

        if (listed)
        {
            search.Value = part.SearchWords;
            problem.Show(part.Problem);
            announcement.Say(part.Announcement);
            noMatches.Show(part.NoMatches);
            groups.Shown(shownGroups.Count > 0);
            ShowGroups(part, shownGroups);
        }
    }

    // Built-in tools first, then a group for each connection; each group keeps whether it is open while it stays. A group
    // of tools that can be set together starts with the row that sets them all.
    private void ShowGroups(ToolsSectionViewModel part, IReadOnlyList<ToolsSectionViewModel.ToolGroup> shownGroups)
    {
        PreserveOpenGroups(part.Searching);
        List<UIElement> shown = [];

        foreach (var group in shownGroups)
        {
            if (!groupViews.TryGetValue(group.Name, out var view))
            {
                view = new OpenableGroup(open: group.ConnectionId is null);
                groupViews[group.Name] = view;
            }

            view.Show(group.Name, part.GroupDetail(group));
            if (part.Searching)
            {
                view.Open = true;
            }
            List<UIElement> body = [];

            if (group.Tools.Count == 0)
            {
                if (!emptyHints.TryGetValue(group.Name, out var empty))
                {
                    empty = BotParts.Hint();
                    emptyHints[group.Name] = empty;
                }

                empty.Show(ToolsSectionViewModel.Empty(group));
                body.Add(empty);
            }

            if (!part.Searching && ToolsSectionViewModel.OffersQuick(group))
            {
                if (!quickRows.TryGetValue(group.Name, out var quick))
                {
                    quick = new QuickGrantRow(part, group);
                    quickRows[group.Name] = quick;
                }

                quick.Show(part, group);
                body.Add(quick);
            }

            foreach (var tool in group.Tools)
            {
                if (!rows.TryGetValue(tool.ToolId, out var row))
                {
                    row = new ToolRowView(part, tool);
                    rows[tool.ToolId] = row;
                }

                row.Show(tool, group);
                body.Add(row);
            }

            if (!view.Body.SequenceEqual(body))
            {
                view.Body.Clear();
                foreach (var item in body)
                {
                    (VisualTreeHelper.GetParent(item) as Panel)?.Children.Remove(item);
                    view.Body.Add(item);
                }
            }

            shown.Add(view);
        }

        if (!groups.Children.SequenceEqual(shown))
        {
            groups.Fill(shown);
        }
    }

    private void PreserveOpenGroups(bool nowSearching)
    {
        if (searching == nowSearching)
        {
            return;
        }

        if (nowSearching)
        {
            foreach (var (name, view) in groupViews)
            {
                openBeforeSearch[name] = view.Open;
            }
        }
        else
        {
            foreach (var (name, open) in openBeforeSearch)
            {
                if (groupViews.TryGetValue(name, out var view))
                {
                    view.Open = open;
                }
            }

            openBeforeSearch.Clear();
        }

        searching = nowSearching;
    }

    #endregion
}
