namespace Drover.Native.Pages;

/// <summary>
/// The Routines section of the bot editor. Its job: decide what this bot does on its own and when, and check that
/// it did.
/// </summary>
public sealed class RoutinesSectionView : EditorPart
{
    #region Private Fields

    private readonly TextBlock loading = BotParts.Hint(RoutinesSectionViewModel.LoadingRoutines);

    private readonly HiddenStatus announcement = new();

    private readonly NamedGroup list = new(RoutinesSectionViewModel.ListName, "DvSpace3");

    private readonly TextBlock empty = BotParts.Hint();

    private readonly ContentControl form = new() { HorizontalContentAlignment = HorizontalAlignment.Stretch, IsTabStop = false };

    private readonly StackPanel addArea = new();

    private readonly Button add;

    private readonly Button addReview;

    private readonly Dialog runDialog = new() { Title = RoutinesSectionViewModel.RunTitle };

    private readonly TextBlock runWords = Styles.Text(null, "DvTextParagraph");

    private readonly TextBlock runPrompt = Styles.Text(null, "DvTextParagraph");

    private readonly Button runConfirm;

    private readonly Dialog removeDialog = new() { Title = RoutinesSectionViewModel.RemoveTitle };

    private readonly TextBlock removingWords = Styles.Text(null, "DvTextParagraph");

    private readonly Button removeConfirm;

    private readonly Dialog secretDialog;

    private readonly TextBlock secretAddress = Secretish();

    private readonly TextBlock secretText = Secretish();

    private readonly CopyButton copySecret = new() { Label = RoutinesSectionViewModel.CopySecret, Ink = "DvText2", VerticalAlignment = VerticalAlignment.Top };

    private readonly UIElement secretBody;

    private readonly UIElement secretActions;

    private readonly UIElement leaveBody = Styles.Text(RoutinesSectionViewModel.LeaveSecretWords, "DvTextParagraph");

    private readonly UIElement leaveActions;

    private readonly Button goBack;

    private readonly Dialog replaceDialog = new() { Title = RoutinesSectionViewModel.ReplaceTitle };

    private readonly TextBlock replacingWords = Styles.Text(null, "DvTextParagraph");

    private readonly Button replaceConfirm;

    private readonly Dictionary<Guid, RoutineRowView> rows = [];

    private RoutineForm? shownForm;

    private bool showing;

    #endregion

    #region Constructors

    public RoutinesSectionView(BotEditorViewModel editor)
        : base(editor)
    {
        var part = editor.RoutinesPart;
        AutomationProperties.SetLiveSetting(loading, AutomationLiveSetting.Polite);
        add = BotParts.IconAction(IconName.Plus, RoutinesSectionViewModel.AddRoutine, part.Add);
        addReview = BotParts.Action(RoutinesSectionViewModel.AddReviewLabel, part.AddReview);
        addArea.Spacing = Tokens.Number("DvSpace2");
        addArea.Children.Add(add);
        addArea.Children.Add(addReview);
        runConfirm = BotParts.Action(RoutinesSectionViewModel.RunConfirm, () => _ = part.RunConfirmed(), ButtonKind.Primary);
        removeConfirm = BotParts.Action(RoutinesSectionViewModel.RemoveRoutine, () => _ = part.Remove(), ButtonKind.Danger);
        var promptBox = new Border { Child = runPrompt, Padding = new(Tokens.Number("DvSpace3")), BorderThickness = new(Tokens.Number("DvBorder")) };
        promptBox.WhenShownOrRethemed(() => promptBox.BorderBrush = Tokens.Brush(promptBox, "DvLine"));
        runDialog.Body = BotParts.Column("DvSpace3", runWords, promptBox);
        runDialog.Actions = Actions(BotParts.Action(RoutinesSectionViewModel.DoNotRun, () => part.SetConfirmingRun(false)), runConfirm);
        removeDialog.Body = BotParts.Column("DvSpace3", removingWords, Styles.Text(RoutinesSectionViewModel.RemoveWords, "DvTextParagraph"));
        removeDialog.Actions = Actions(BotParts.Action(RoutinesSectionViewModel.KeepRoutine, () => part.SetConfirming(false)), removeConfirm);
        replaceConfirm = BotParts.Action(RoutinesSectionViewModel.ReplaceConfirm, () => _ = part.ReplaceSecret(), ButtonKind.Danger);
        replaceDialog.Body = BotParts.Column("DvSpace3", replacingWords, Styles.Text(RoutinesSectionViewModel.ReplaceWords, "DvTextParagraph"));
        replaceDialog.Actions = Actions(BotParts.Action(RoutinesSectionViewModel.Cancel, () => part.SetConfirmingReplace(false)), replaceConfirm);
        replaceDialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) => Closed(replaceDialog, part.SetConfirmingReplace));
        var copyAddress = new CopyButton { Label = RoutinesSectionViewModel.CopyAddress, Ink = "DvText2", VerticalAlignment = VerticalAlignment.Top };
        copyAddress.Text = () => part.Revealed?.Address ?? string.Empty;
        copySecret.Text = () => part.Revealed?.Secret ?? string.Empty;
        copySecret.CopySucceeded += part.SecretWasCopied;
        secretBody = BotParts.Column(
            "DvSpace3",
            Styles.Text(RoutinesSectionViewModel.SecretWords, "DvTextParagraph"),
            Copyable(RoutinesSectionViewModel.AddressLabel, secretAddress, copyAddress),
            Copyable(RoutinesSectionViewModel.SecretLabel, secretText, copySecret));
        secretActions = Actions(BotParts.Action(RoutinesSectionViewModel.SecretDone, () => part.CloseSecret(), ButtonKind.Primary));
        goBack = BotParts.Action(RoutinesSectionViewModel.GoBack, part.BackToSecret);
        leaveActions = Actions(
            goBack,
            BotParts.Action(RoutinesSectionViewModel.LeaveWithoutCopying, part.LeaveSecret, ButtonKind.Danger));
        secretDialog = new Dialog
        {
            Title = RoutinesSectionViewModel.SecretTitle,
            Body = secretBody,
            Actions = secretActions,
            InitialFocus = copySecret,
            Closing = part.CloseSecret,
        };
        runDialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) => Closed(runDialog, part.SetConfirmingRun));
        removeDialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) => Closed(removeDialog, part.SetConfirming));

        foreach (var child in new UIElement[] { loading, list, empty, form, addArea })
        {
            Parts.Add(child);
        }

        Beside(announcement);
        Beside(runDialog);
        Beside(removeDialog);
        Beside(replaceDialog);
        Beside(secretDialog);
    }

    #endregion

    #region Private Methods

    protected override void Update()
    {
        var part = Editor.RoutinesPart;
        showing = true;
        loading.Shown(part.Loading);
        announcement.Say(part.Announcement);
        ShowRows(part);
        empty.Shown(!part.Loading && part.EmptyWords is not null).Show(part.EmptyWords);
        ShowForm(part);
        addArea.Shown(!part.Loading && part.AddShown);
        runWords.Show(part.RunWords);
        runPrompt.Show(part.Running?.Prompt);
        runConfirm.IsEnabled = removeConfirm.IsEnabled = replaceConfirm.IsEnabled = !part.Busy;
        replacingWords.Show(part.ReplacingWords);
        replaceDialog.Open = part.ConfirmingReplace;
        ShowSecret(part);
        removingWords.Show(part.RemovingWords);
        runDialog.Open = part.ConfirmingRun;
        removeDialog.Open = part.Confirming;
        showing = false;
        MoveFocus(part);
    }

    // The secret is in the dialog only while it is open, and the question about leaving it takes its place.
    private void ShowSecret(RoutinesSectionViewModel part)
    {
        secretAddress.Show(part.Revealed?.Address);
        secretText.Show(part.Revealed?.Secret);
        var (body, actions) = part.AskingToLeaveSecret ? (leaveBody, leaveActions) : (secretBody, secretActions);

        // The control that had the focus leaves with the body it was in, so the focus moves to what replaced it:
        // "Go back" in the question, or the secret's copy button on the way back.
        if (!ReferenceEquals(secretDialog.Body, body))
        {
            var swapping = secretDialog.Open;
            (secretDialog.Body, secretDialog.Actions) = (body, actions);

            if (swapping)
            {
                DispatcherQueue.TryEnqueue(() =>
                {
                    if (part.AskingToLeaveSecret)
                    {
                        goBack.TakeFocus();
                    }
                    else
                    {
                        copySecret.TakeFocus();
                    }
                });
            }
        }

        secretDialog.Open = part.Revealed is not null;
    }

    // A value to copy: its name above it, the value in a monospace face that wraps anywhere, and its copy button.
    private static StackPanel Copyable(string name, TextBlock value, CopyButton copy)
    {
        var line = new Grid { ColumnSpacing = Tokens.Number("DvSpace1") };
        line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(copy, 1);
        line.Children.Add(value);
        line.Children.Add(copy);
        AutomationProperties.SetName(value, name);
        return BotParts.Column("DvSpace1", BotParts.ChoiceLabel(name), line);
    }

    private static TextBlock Secretish()
    {
        var text = BotParts.Mono();
        text.TextWrapping = TextWrapping.Wrap;
        text.IsTextSelectionEnabled = true;
        return text;
    }

    private void ShowRows(RoutinesSectionViewModel part)
    {
        List<UIElement> shown = [];

        foreach (var schedule in part.Loading ? [] : part.Schedules)
        {
            if (!rows.TryGetValue(schedule.Id, out var row))
            {
                row = new RoutineRowView(part, schedule);
                rows[schedule.Id] = row;
            }

            row.Show(schedule);
            shown.Add(row);
        }

        list.Shown(shown.Count > 0);
        if (!list.Children.SequenceEqual(shown))
        {
            list.Fill(shown);
        }
    }

    // The form is made each time it opens, for a new routine or the one being changed, and kept while it is open.
    private void ShowForm(RoutinesSectionViewModel part)
    {
        if (!part.Editing)
        {
            shownForm = null;
        }
        else if (shownForm is null || shownForm.EditedId != part.EditedId)
        {
            shownForm = new RoutineForm(part);
        }

        if (!ReferenceEquals(form.Content, shownForm))
        {
            form.Content = shownForm;
        }

        form.Shown(shownForm is not null);
        shownForm?.Show();
    }

    // Focus goes where the control a person used went: into the form that opened, or back to the add button.
    private void MoveFocus(RoutinesSectionViewModel part)
    {
        if (part.TakeFocus() is { } target)
        {
            DispatcherQueue.TryEnqueue(() =>
            {
                if (target is RoutineFocus.Form)
                {
                    shownForm?.TakeFocus();
                }
                else if (target is RoutineFocus.AddReview)
                {
                    addReview.TakeFocus();
                }
                else
                {
                    add.TakeFocus();
                }
            });
        }
    }

    private void Closed(Dialog dialog, Action<bool> close)
    {
        if (!showing && !dialog.Open)
        {
            close(false);
        }
    }

    private static StackPanel Actions(params UIElement[] buttons)
    {
        var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        foreach (var button in buttons)
        {
            actions.Children.Add(button);
        }

        return actions;
    }

    #endregion
}
