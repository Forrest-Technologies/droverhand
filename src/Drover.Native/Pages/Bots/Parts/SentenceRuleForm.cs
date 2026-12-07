namespace Drover.Native.Pages;

/// <summary>
/// The preview of a rule read from one sentence: when, then, and which tools, then save. The choices stack, so a
/// narrow window does not scroll sideways.
/// </summary>
public sealed class SentenceRuleForm : StackPanel
{
    #region Private Fields

    private readonly RulesSectionViewModel part;

    private readonly RuleDraft draft;

    private readonly Select when;

    private readonly Select then;

    private readonly Select applies;

    private readonly StackPanel tools = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly TextBlock sentence = Styles.Text(null, "DvTextParagraph");

    private readonly TextBlock note = BotParts.Hint();

    private readonly Disclosure more = new() { Title = RulesSectionViewModel.MoreLabel };

    private readonly Field sure;

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly Button cancel;

    private readonly Button save;

    private bool showing;

    private bool toolsBuilt;

    #endregion

    #region Constructors

    public SentenceRuleForm(RulesSectionViewModel part, RuleDraft draft)
    {
        (this.part, this.draft) = (part, draft);
        Spacing = Tokens.Number("DvSpace3");
        when = new Select { Label = RulesSectionViewModel.WhenLabel }.OnChanged(() => showing, part.MoveSentenceTo);
        then = new Select { Label = RulesSectionViewModel.ThenLabel }.OnChanged(() => showing, part.ChooseSentenceThen);
        applies = new Select { Label = RulesSectionViewModel.AppliesLabel }.OnChanged(() => showing, part.ChooseSentenceApplies);
        sure = new Field { Label = RulesSectionViewModel.HowSureLabel }.OnChanged(() => showing, value => part.Change(() => draft.Confidence = value));
        more.Body = sure;
        sentence.TextWrapping = TextWrapping.Wrap;
        note.TextWrapping = TextWrapping.Wrap;
        cancel = BotParts.Action(RulesSectionViewModel.Cancel, part.CancelSentence);
        save = BotParts.Action(RulesSectionViewModel.SaveSentence, Save, ButtonKind.Primary);
        AutomationProperties.SetAutomationId(this, "SentenceRulePreview");

        var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace1") };
        actions.Children.Add(cancel);
        actions.Children.Add(save);

        foreach (var child in new UIElement[] { when, then, applies, tools, sentence, note, more, problem, actions })
        {
            Children.Add(child);
        }
    }

    #endregion

    #region Public Methods

    public void Show()
    {
        showing = true;
        when.Show([.. RuleWords.SentenceWhen.Select(choice => new ChoiceOption(choice.Value, choice.Label))], draft.Checkpoint);
        then.Show([.. RuleWords.SentenceThen(draft.Checkpoint).Select(choice => new ChoiceOption(choice.Value, choice.Label))], draft.Effect);
        applies.Shown(part.AppliesShown);

        if (part.AppliesShown)
        {
            applies.Show([.. RuleWords.SentenceApplies.Select(choice => new ChoiceOption(choice.Value, choice.Label))], draft.Applies);
        }

        ShowTools();
        sentence.Text = part.SentencePreview;
        note.Shown(part.ReadingNote is not null).Show(part.ReadingNote);
        sure.Show(draft.Confidence);
        problem.Show(part.Problem);
        cancel.IsEnabled = save.IsEnabled = !part.Busy;
        showing = false;
    }

    #endregion

    #region Private Methods

    // Save reads How sure now while that section is open. A click can arrive before the field's change event has
    // updated the draft. A closed section is not on the page, so the draft already has the value.
    private void Save()
    {
        if (more.Open)
        {
            part.Change(() => draft.Confidence = sure.ReadValue());
        }

        _ = part.Save();
    }

    // The tool boxes are built once, the first time the sentence covers chosen tools.
    private void ShowTools()
    {
        tools.Shown(part.ChosenToolsShown);

        if (!part.ChosenToolsShown || toolsBuilt)
        {
            return;
        }

        toolsBuilt = true;

        if (part.ToolNames.Count == 0)
        {
            tools.Children.Add(BotParts.Hint(RulesSectionViewModel.NoTools));
            return;
        }

        tools.Children.Add(BotParts.ChoiceLabel(RulesSectionViewModel.ToolsLegend));

        foreach (var tool in part.ToolNames)
        {
            var box = new CheckItem(tool, machine: true);
            box.Show(draft.ChosenTools.Contains(tool));
            box.Changed += on => part.Check(draft.ChosenTools, tool, on);
            tools.Children.Add(box);
        }
    }

    #endregion
}
