namespace Drover.Native.Pages;

/// <summary>
/// One block of a space's instructions. An owner or admin edits its name and words, turns it on or off, moves it and
/// removes it; a member reads it, with a badge when bots are not given it.
/// </summary>
public sealed class InstructionBlockRow : Grid
{
    #region Private Fields

    private readonly InstructionsViewModel model;

    private readonly Guid key;

    private readonly StackPanel editing = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly StackPanel reading = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly Field name = new() { Label = InstructionsViewModel.BlockNameLabel, MaxLength = FieldLimits.InstructionBlockName };

    private readonly TextArea text = new() { Label = InstructionsViewModel.BlockTextLabel, Rows = 5, MaxLength = FieldLimits.InstructionBlock };

    private readonly Switch enabled = new() { Label = InstructionsViewModel.BlockOnLabel };

    private readonly IconButton up = new() { Icon = IconName.ChevronUp };

    private readonly IconButton down = new() { Icon = IconName.ChevronDown };

    private readonly IconButton remove = new() { Icon = IconName.Remove };

    private readonly TextBlock title = PageParts.CardTitle(string.Empty);

    private readonly Badge off = new() { Text = InstructionsViewModel.OffBadge };

    private readonly TextBlock words = Styles.Text(null, "DvTextParagraph");

    private bool showing;

    #endregion

    #region Constructors

    public InstructionBlockRow(InstructionsViewModel model, Guid key)
    {
        this.model = model;
        this.key = key;
        name.OnChanged(() => showing, value => model.EditBlock(key, block => block.Name = value));
        text.OnChanged(() => showing, value => model.EditBlock(key, block => block.Text = value));
        enabled.OnChanged(() => showing, on => model.EditBlock(key, block => block.Enabled = on));
        up.Click += (_, _) => Move(-1);
        down.Click += (_, _) => Move(1);
        remove.Click += (_, _) => model.RemoveBlock(key);

        var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace1") };
        actions.Children.Add(up);
        actions.Children.Add(down);
        actions.Children.Add(remove);
        editing.Children.Add(name);
        editing.Children.Add(text);
        editing.Children.Add(PageParts.Row(enabled, actions));

        var heading = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        off.VerticalAlignment = VerticalAlignment.Center;
        heading.Children.Add(title);
        heading.Children.Add(off);
        reading.Children.Add(heading);
        reading.Children.Add(words);

        var card = new Facet { Padding = new(Tokens.Number("DvSpace4")) };
        var column = new StackPanel();
        column.Children.Add(editing);
        column.Children.Add(reading);
        card.Children.Add(column);
        Children.Add(card);
    }

    #endregion

    #region Public Methods

    public void Show(InstructionBlockDraft block, int index, int count, bool canManage)
    {
        showing = true;
        try
        {
            editing.Shown(canManage);
            reading.Shown(!canManage);
            name.Show(block.Name);
            text.Show(block.Text);
            enabled.Show(block.Enabled);
            up.Label = InstructionsViewModel.MoveUpLabel(block);
            down.Label = InstructionsViewModel.MoveDownLabel(block);
            remove.Label = InstructionsViewModel.RemoveLabel(block);
            up.IsEnabled = index > 0;
            down.IsEnabled = index < count - 1;
            title.Show(block.Name);
            off.Shown(!block.Enabled);
            words.Show(block.Text);
        }
        finally
        {
            showing = false;
        }
    }

    /// <summary>Puts the focus on the name, for a block that was just added.</summary>
    public void TakeFocus() => name.TakeFocus();

    #endregion

    #region Private Methods

    // A moved row keeps the focus on the button that moved it, so the keyboard can move it again.
    private void Move(int step)
    {
        model.MoveBlock(key, step);
        (step < 0 ? up : down).Focus(FocusState.Programmatic);
    }

    #endregion
}
