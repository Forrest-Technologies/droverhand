namespace Drover.Native.Pages;

/// <summary>
/// What the space adds after the bot's own instructions, read only, with the way to change it and the switch that
/// keeps it out of this bot. The person's style is not listed: it belongs to each person, and it applies either way.
/// </summary>
public sealed class SpaceAddsView : StackPanel
{
    #region Private Fields

    private readonly BotEditorViewModel editor;

    private readonly StackPanel blocks = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly TextBlock none = BotParts.Hint(BotEditorViewModel.SpaceAddsNone);

    private readonly Switch ignore;

    private IReadOnlyList<SpaceInstructionBlock> shown = [];

    #endregion

    #region Constructors

    public SpaceAddsView(BotEditorViewModel editor, Func<bool> quiet)
    {
        this.editor = editor;
        Spacing = Tokens.Number("DvSpace2");
        ignore = new Switch
        {
            Label = BotEditorViewModel.IgnoreSpaceLabel,
            About = BotEditorViewModel.IgnoreSpaceAbout,
        }.OnChanged(quiet, on => editor.Edit(draft => draft.IgnoresSpaceInstructions = on));
        AutomationProperties.SetAutomationId(ignore, "IgnoreSpaceInstructions");

        var change = new Link { Text = BotEditorViewModel.SpaceAddsLink, Address = Addresses.Instructions };
        AutomationProperties.SetAutomationId(change, "ChangeSpaceInstructions");
        AutomationProperties.SetName(blocks, BotEditorViewModel.SpaceAddsTitle);
        Children.Add(BotParts.ChoiceLabel(BotEditorViewModel.SpaceAddsTitle));
        Children.Add(BotParts.Hint(BotEditorViewModel.SpaceAddsAbout));
        Children.Add(none);
        Children.Add(blocks);
        Children.Add(change);
        Children.Add(ignore);
    }

    #endregion

    #region Public Methods

    public void Show()
    {
        this.Shown(editor.SpaceAdds is not null);
        var current = editor.SpaceBlocks;
        none.Shown(current.Count == 0);
        ignore.Show(editor.Draft?.IgnoresSpaceInstructions ?? false);

        if (shown.SequenceEqual(current))
        {
            return;
        }

        shown = current;
        blocks.Children.Clear();
        foreach (var block in current)
        {
            var name = Styles.Text(block.Name, "DvTextLabel");
            var words = Styles.Text(block.Text, "DvTextParagraph");
            words.Inked("DvText2");
            blocks.Children.Add(PageParts.Column(name, words));
        }
    }

    #endregion
}
