namespace Drover.Native.Pages;

/// <summary>
/// Instructions written once for every bot. Its job: let an owner or admin write what every bot in the space reads,
/// and let each person choose the style every bot answers them in. The person's own style comes first on the screen,
/// because everyone can change it; the space's blocks follow, editable by owners and admins and read only for members.
/// </summary>
public sealed class InstructionsPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly InstructionsViewModel model = Make<InstructionsViewModel>();

    private readonly ContentPresenter notice = new();

    private readonly StackPanel ready = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly TextArea style = new()
    {
        Label = InstructionsViewModel.StyleLabel,
        Rows = 4,
        Hint = InstructionsViewModel.StyleAbout,
        MaxLength = FieldLimits.OutputStyle,
    };

    private readonly Button clearStyle = new()
    {
        Content = InstructionsViewModel.ClearStyleLabel,
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private readonly StackPanel blocks = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly TextBlock noBlocks = Styles.Text(InstructionsViewModel.NoBlocks, "DvTextSecondary");

    private readonly TextBlock memberNote = Styles.Text(InstructionsViewModel.MemberNote, "DvTextSecondary");

    private readonly TextBlock total = BotParts.Hint();

    private readonly Button addBlock = new() { Content = InstructionsViewModel.AddBlockLabel, HorizontalAlignment = HorizontalAlignment.Left };

    private readonly TextArea defaultStyle = new()
    {
        Label = InstructionsViewModel.DefaultStyleLabel,
        Rows = 3,
        Hint = InstructionsViewModel.DefaultStyleAbout,
        MaxLength = FieldLimits.OutputStyle,
    };

    private readonly StackPanel defaultStyleRead = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly TextBlock defaultStyleText = Styles.Text(null, "DvTextParagraph");

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote saved = new() { Kind = NoteKind.Ok };

    private readonly Button save = new() { Content = InstructionsViewModel.SaveLabel, Kind = ButtonKind.Primary, HorizontalAlignment = HorizontalAlignment.Left };

    // One row per block, kept while the blocks change, so the field a person types in keeps the focus.
    private readonly Dictionary<Guid, InstructionBlockRow> rows = [];

    private string? noticeShown;

    private bool showing;

    #endregion

    #region Constructors

    public InstructionsPage()
    {
        Content = layout;
        layout.Body.Add(new ScreenHeader { Title = InstructionsViewModel.ScreenTitle });
        layout.Body.Add(Styles.Text(InstructionsViewModel.Job, "DvTextParagraph"));
        layout.Body.Add(notice);
        layout.Body.Add(ready);

        AutomationProperties.SetAutomationId(style, "OutputStyleField");
        AutomationProperties.SetAutomationId(defaultStyle, "DefaultStyleField");
        AutomationProperties.SetAutomationId(addBlock, "AddInstructionBlock");
        AutomationProperties.SetAutomationId(save, "SaveInstructions");
        style.OnChanged(() => showing, model.UpdateStyle);
        defaultStyle.OnChanged(() => showing, model.UpdateDefaultStyle);
        clearStyle.Click += (_, _) => model.ClearStyle();
        addBlock.Click += (_, _) => AddBlock();
        save.Click += async (_, _) => await model.Save();

        ready.Children.Add(StyleSection());
        ready.Children.Add(SpaceSection());
        ready.Children.Add(Styles.Text(InstructionsViewModel.GrantsNothing, "DvTextSecondary"));
        ready.Children.Add(problem);
        ready.Children.Add(saved);
        ready.Children.Add(save);

        model.PropertyChanged += (_, _) => Refresh();
        Unloaded += (_, _) => model.Leave();
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Instructions · DroverHand";

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => model.Open();

    private StackPanel StyleSection()
    {
        var presets = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
        foreach (var preset in InstructionsViewModel.Presets)
        {
            presets.Children.Add(BotParts.Action(preset.Name, () => model.StartFrom(preset.Name)));
        }

        AutomationProperties.SetName(presets, InstructionsViewModel.StartFromLabel);
        return PageParts.Column(
            PageParts.CardTitle(InstructionsViewModel.StyleTitle),
            Styles.Text(InstructionsViewModel.StartFromLabel, "DvTextLabel"),
            presets,
            style,
            clearStyle);
    }

    private StackPanel SpaceSection()
    {
        defaultStyleRead.Children.Add(Styles.Text(InstructionsViewModel.DefaultStyleLabel, "DvTextLabel"));
        defaultStyleRead.Children.Add(defaultStyleText);
        return PageParts.Column(
            PageParts.CardTitle(InstructionsViewModel.SpaceTitle),
            Styles.Text(InstructionsViewModel.SpaceAbout, "DvTextParagraph"),
            memberNote,
            noBlocks,
            blocks,
            total,
            addBlock,
            defaultStyle,
            defaultStyleRead);
    }

    private void AddBlock()
    {
        model.AddBlock();
        if (model.Blocks.Count > 0 && rows.TryGetValue(model.Blocks[^1].Key, out var added))
        {
            added.TakeFocus();
        }
    }

    private void Refresh()
    {
        showing = true;
        try
        {
            ShowNotice();
            ready.Shown(model.State is ProjectScreenState.Ready);
            if (model.State is not ProjectScreenState.Ready)
            {
                return;
            }

            style.Show(model.Style);
            clearStyle.IsEnabled = model.Style.Length > 0;
            memberNote.Shown(!model.CanManage);
            noBlocks.Shown(model.Blocks.Count == 0);
            ShowBlocks();
            total.Show(model.TotalNote);
            total.Shown(model.CanManage);
            total.Foreground = Tokens.Brush(total, model.Blocks.Sum(block => block.Text.Trim().Length) > FieldLimits.SpaceInstructions ? "DvDanger" : "DvText2");
            addBlock.Shown(model.CanManage && model.Blocks.Count < FieldLimits.InstructionBlocks);
            defaultStyle.Shown(model.CanManage);
            defaultStyle.Show(model.DefaultStyle);
            defaultStyleRead.Shown(!model.CanManage);
            defaultStyleText.Show(model.DefaultStyle.Length > 0 ? model.DefaultStyle : InstructionsViewModel.NoDefaultStyle);
            problem.Show(model.Problem);
            saved.Show(model.Notice);
            save.Content = model.Working ?? InstructionsViewModel.SaveLabel;
            save.IsEnabled = model.HasChanges && model.Working is null;
        }
        finally
        {
            showing = false;
        }
    }

    // Rows follow the blocks' order. A row that is already shown is moved, not made again.
    private void ShowBlocks()
    {
        foreach (var gone in rows.Keys.Where(key => model.Blocks.All(block => block.Key != key)).ToList())
        {
            blocks.Children.Remove(rows[gone]);
            rows.Remove(gone);
        }

        for (var index = 0; index < model.Blocks.Count; index++)
        {
            var block = model.Blocks[index];
            if (!rows.TryGetValue(block.Key, out var row))
            {
                row = rows[block.Key] = new InstructionBlockRow(model, block.Key);
            }

            if (index >= blocks.Children.Count || !ReferenceEquals(blocks.Children[index], row))
            {
                blocks.Children.Remove(row);
                blocks.Children.Insert(index, row);
            }

            row.Show(block, index, model.Blocks.Count, model.CanManage);
        }
    }

    // The state that takes the screen's place is made once for each state, so its button keeps the focus.
    private void ShowNotice()
    {
        var state = model.State switch
        {
            ProjectScreenState.Loading => "loading",
            ProjectScreenState.Failed => $"failed:{model.LoadProblem}",
            _ => null,
        };

        if (state == noticeShown)
        {
            return;
        }

        noticeShown = state;
        notice.Content = state switch
        {
            null => null,
            "loading" => PageParts.Waiting(InstructionsViewModel.Loading),
            _ => Failed(),
        };
    }

    private EmptyState Failed()
    {
        var failed = new EmptyState
        {
            Title = InstructionsViewModel.LoadFailedTitle,
            Cause = model.LoadProblem ?? string.Empty,
            ActionLabel = InstructionsViewModel.TryAgain,
        };
        failed.Action += async (_, _) => await model.Load();
        return failed;
    }

    #endregion
}
