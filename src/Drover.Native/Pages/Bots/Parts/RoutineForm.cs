namespace Drover.Native.Pages;

/// <summary>
/// A routine being written or changed: what to ask the bot, when, and where it answers. A new routine is saved off,
/// and the form says so.
/// </summary>
public sealed class RoutineForm : NamedGroup
{
    #region Private Fields

    private readonly RoutinesSectionViewModel part;

    private readonly TextBlock legend = BotParts.ChoiceLabel(string.Empty);

    private readonly TextArea prompt;

    private readonly Select starts;

    private readonly TextBlock calledHint = BotParts.Hint(RoutinesSectionViewModel.CalledHint);

    private readonly StatusNote callsOff = new() { Kind = NoteKind.Info };

    private readonly RoutineWhenView when;

    private readonly Select where;

    private readonly TextBlock quietHint = BotParts.Hint(RoutinesSectionViewModel.QuietHint);

    private readonly TextBlock reviewHint = BotParts.Hint(RoutinesSectionViewModel.ReviewHint);

    private readonly TextBlock savedOff = BotParts.Hint(RoutinesSectionViewModel.SavedOff);

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly Button cancel;

    private readonly Button save;

    private bool showing;

    #endregion

    #region Constructors

    public RoutineForm(RoutinesSectionViewModel part)
        : base(string.Empty, "DvSpace3")
    {
        this.part = part;
        EditedId = part.EditedId;
        prompt = new TextArea { Rows = 3, Value = part.Prompt }.OnChanged(() => showing, value => part.Prompt = value);
        starts = new Select { Label = RoutinesSectionViewModel.StartsLabel }.OnChanged(() => showing, value => _ = part.ChooseTrigger(value));
        when = new RoutineWhenView(part);
        where = new Select { Label = RoutinesSectionViewModel.WhereLabel }.OnChanged(() => showing, value =>
        {
            part.ThreadMode = value;
            quietHint.Shown(part.QuietHintShown);
        });
        cancel = BotParts.Action(RoutinesSectionViewModel.Cancel, part.CancelForm);
        save = BotParts.Action(string.Empty, () => _ = part.Save(), ButtonKind.Primary);
        var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2"), HorizontalAlignment = HorizontalAlignment.Right };
        actions.Children.Add(cancel);
        actions.Children.Add(save);

        foreach (var child in new UIElement[]
        {
            legend, reviewHint, prompt, BotParts.Column("DvSpace1", starts, calledHint), callsOff, when,
            BotParts.Column("DvSpace1", where, quietHint), savedOff, problem, actions,
        })
        {
            Children.Add(child);
        }
    }

    #endregion

    #region Properties

    /// <summary>The routine this form changes, or null for a new one.</summary>
    public Guid? EditedId { get; }

    #endregion

    #region Public Methods

    public void Show()
    {
        showing = true;
        legend.Show(part.FormLegend);
        Describe(part.FormLegend);
        prompt.Label = part.PromptLabel;
        starts.Shown(part.StartsShown);
        starts.Show(RoutinesSectionViewModel.Starts, part.Trigger);
        calledHint.Shown(part.StartsShown && part.IsCalled);
        callsOff.Show(part.CallsOffWords);
        when.Shown(!part.IsCalled);
        when.Show();
        where.Shown(!part.IsDailyReview);
        where.Show(RoutinesSectionViewModel.ThreadModes, part.ThreadMode);
        reviewHint.Shown(part.IsDailyReview);
        quietHint.Shown(part.QuietHintShown);
        savedOff.Shown(part.SavedOffShown);
        problem.Show(part.FormProblem);
        cancel.IsEnabled = save.IsEnabled = !part.Busy;
        save.Content = part.SaveLabel;
        showing = false;
    }

    /// <summary>Takes the focus when the form opens in place of the button that opened it, so it is read out with its name.</summary>
    public void TakeFocus()
    {
        if (part.IsDailyReview)
        {
            StartBringIntoView(new() { AnimationDesired = false, VerticalAlignmentRatio = 0 });
        }

        prompt.TakeFocus();
    }

    #endregion
}
