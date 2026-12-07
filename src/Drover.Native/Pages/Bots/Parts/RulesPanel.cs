namespace Drover.Native.Pages;

/// <summary>
/// Rules a person writes as "when, if, then" and the server enforces, with starters, the form and "Try it": a bot's,
/// in the bot editor's Rules section, or the space's rules for all bots, on the Rules screen.
/// </summary>
public sealed class RulesPanel : Grid
{
    #region Private Fields

    private readonly RulesSectionViewModel part;

    private readonly Action notify;

    private readonly StackPanel parts = new() { Spacing = Tokens.Number("DvSpace4") };

    private bool showing;

    private readonly TextBlock loading = BotParts.Hint(RulesSectionViewModel.LoadingRules);

    private readonly StackPanel loaded = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly TextBlock intro = BotParts.Hint(RuleWords.Intro);

    private readonly TextBlock patternsOff = BotParts.Hint(RuleWords.WrittenPatternsOff);

    private readonly HiddenStatus announcement = new();

    private readonly NamedGroup inherited = new(RulesSectionViewModel.InheritedName, null);

    private readonly NamedGroup own;

    private readonly TextBlock replyNote = BotParts.Hint();

    private readonly StackPanel starts = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly FlowPanel starters = new() { Gap = Tokens.Number("DvSpace2") };

    private IReadOnlyList<RuleStarter>? shownStarters;

    private readonly StackPanel sentenceOffer = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly Field sentenceField;

    private readonly Button sentenceAdd;

    private readonly Link sentenceLink;

    private readonly TextBlock sentenceOff;

    private readonly Button add;

    private readonly StatusNote startProblem = new() { Kind = NoteKind.Danger };

    private readonly ContentControl form = new() { HorizontalContentAlignment = HorizontalAlignment.Stretch, IsTabStop = false };

    private readonly NamedGroup tryIt;

    private readonly Border tryFrame;

    private readonly TextBlock tryHint = BotParts.Hint();

    private readonly Select tryCheckpoint;

    private readonly Select tryTool;

    private readonly TextArea trySample;

    private readonly Button tryButton;

    private readonly StatusNote tryProblem = new() { Kind = NoteKind.Danger };

    private readonly TextBlock trial = Styles.Text(null);

    private readonly TextBlock leftLabel = BotParts.Hint(RulesSectionViewModel.WhatWouldBeLeft);

    private readonly Border left = new();

    private readonly TextBlock leftText = Styles.Text(null, "DvTextCode");

    private readonly Dictionary<Guid, RuleRowView> rows = [];

    private RuleDraft? shownDraft;

    private RuleForm? shownForm;

    private RuleDraft? shownSentence;

    private SentenceRuleForm? shownSentenceForm;

    #endregion

    #region Constructors

    public RulesPanel(RulesSectionViewModel part, Action notify)
    {
        (this.part, this.notify) = (part, notify);
        Children.Add(parts);
        own = new NamedGroup(part.OwnTitle, null);
        AutomationProperties.SetLiveSetting(loading, AutomationLiveSetting.Polite);
        sentenceField = new Field { Label = RulesSectionViewModel.SentenceLabel, Placeholder = RulesSectionViewModel.SentencePlaceholder };
        AutomationProperties.SetAutomationId(sentenceField, "SentenceRuleField");
        sentenceField.Submitted += (_, _) => AddSentence();
        sentenceField.OnChanged(Quiet, value => part.TypeSentence(value));
        sentenceAdd = BotParts.Action(RulesSectionViewModel.AddSentenceLabel, AddSentence);
        AutomationProperties.SetAutomationId(sentenceAdd, "SentenceRuleAdd");
        sentenceLink = new Link { Address = Addresses.Models, Text = RulesSectionViewModel.ConnectModelLine };
        AutomationProperties.SetName(sentenceLink, RulesSectionViewModel.ConnectModelLine);
        AutomationProperties.SetAutomationId(sentenceLink, "SentenceRulesLink");
        sentenceOff = BotParts.Hint(RulesSectionViewModel.SentenceRulesOffLine);
        sentenceOff.TextWrapping = TextWrapping.Wrap;
        AutomationProperties.SetName(sentenceOff, RulesSectionViewModel.SentenceRulesOffLine);
        AutomationProperties.SetAutomationId(sentenceOff, "SentenceRulesLine");
        replyNote.TextWrapping = TextWrapping.Wrap;
        // These words stay plain text. A name or an automation id publishes the line as a named control,
        // and then the sentence is not text on the page.
        sentenceOffer.Children.Add(sentenceField);
        sentenceOffer.Children.Add(sentenceAdd);
        sentenceOffer.Children.Add(sentenceLink);
        sentenceOffer.Children.Add(sentenceOff);
        add = BotParts.IconAction(IconName.Plus, RulesSectionViewModel.WriteRule, part.Add);
        starts.Children.Add(add);
        starts.Children.Add(new NamedGroup(RulesSectionViewModel.StartersLegend, "DvSpace3", BotParts.ChoiceLabel(RulesSectionViewModel.StartersLegend), starters));
        starts.Children.Add(startProblem);

        tryCheckpoint = new Select { Label = RulesSectionViewModel.AsIfLabel }.OnChanged(Quiet, value => Change(() => part.TryCheckpoint = value));
        tryTool = new Select { Label = RulesSectionViewModel.ToolLabel }.OnChanged(Quiet, part.ChooseTryTool);
        trySample = new TextArea { Rows = 3 }.OnChanged(Quiet, value => part.TrySample = value);
        tryButton = BotParts.Action(RulesSectionViewModel.TryButton, () => _ = part.Try());
        var pair = new PairPanel();
        pair.Children.Add(tryCheckpoint);
        pair.Children.Add(tryTool);
        leftText.TextWrapping = TextWrapping.Wrap;
        leftText.IsTextSelectionEnabled = true;
        left.Child = leftText;
        left.Padding = new(Tokens.Number("DvSpace3"));
        left.WhenShownOrRethemed(() => left.Background = Tokens.Brush(left, "DvBg2"));
        var result = BotParts.Column("DvSpace2", trial, leftLabel, left);
        AutomationProperties.SetLiveSetting(result, AutomationLiveSetting.Polite);
        tryIt = new NamedGroup(
            RulesSectionViewModel.TryLegend, "DvSpace3", BotParts.ChoiceLabel(RulesSectionViewModel.TryLegend), tryHint, pair, trySample, tryButton, tryProblem, result);
        tryFrame = new Border { Child = tryIt, Padding = new(0, Tokens.Number("DvSpace4"), 0, 0), BorderThickness = new(0, Tokens.Number("DvBorder"), 0, 0) };
        tryFrame.WhenShownOrRethemed(() => tryFrame.BorderBrush = Tokens.Brush(tryFrame, "DvLine"));

        foreach (var child in new UIElement[] { intro, patternsOff, sentenceOffer, inherited, own, replyNote, starts, form, tryFrame })
        {
            loaded.Children.Add(child);
        }

        parts.Children.Add(loading);
        parts.Children.Add(loaded);
        // Words only read out take no place among the parts.
        Children.Add(announcement);
    }

    #endregion

    #region Public Methods

    /// <summary>Writes what the view model holds now into the controls.</summary>
    public void Show()
    {
        showing = true;
        try
        {
            Update();
        }
        finally
        {
            showing = false;
        }
    }

    #endregion

    #region Private Methods

    private bool Quiet() => showing;

    private void Update()
    {
        loading.Shown(part.Loading);
        loaded.Shown(!part.Loading);

        if (part.Loading)
        {
            return;
        }

        intro.Shown(part.IntroShown);
        patternsOff.Shown(!part.WrittenPatterns);
        ShowSentence();
        announcement.Say(part.Announcement);
        replyNote.Shown(part.ReplyNote is not null).Show(part.ReplyNote);
        ShowRules(inherited, part.Inherited, part.Busy);
        ShowRules(own, part.Own, part.Busy);
        starts.Shown(part.CanChange && part.Draft is null && part.SentenceDraft is null);
        ShowStarters();
        startProblem.Show(part.Draft is null && part.SentenceDraft is null ? part.Problem : null);
        ShowForm();
        ShowTrial();
        MoveFocus();
    }

    // The row that was used is gone, so focus goes to the button that starts a new rule.
    private void MoveFocus()
    {
        if (part.TakeFocus() is RuleFocus.Add)
        {
            DispatcherQueue.TryEnqueue(() => add.TakeFocus());
        }
    }

    private void ShowRules(NamedGroup list, IReadOnlyList<BotRuleResponse> rules, bool busy)
    {
        List<UIElement> shown = [];

        foreach (var rule in rules)
        {
            if (!rows.TryGetValue(rule.Id, out var row))
            {
                row = new RuleRowView(part, rule);
                rows[rule.Id] = row;
            }

            row.Show(rule, busy);
            shown.Add(row);
        }

        list.Shown(shown.Count > 0);
        if (!list.Children.SequenceEqual(shown))
        {
            list.Fill(shown);
        }
    }

    private void ShowStarters()
    {
        if (!ReferenceEquals(shownStarters, part.Starters))
        {
            shownStarters = part.Starters;
            starters.Children.Clear();
            foreach (var starter in part.Starters)
            {
                // A long starter wraps inside its button instead of running past the edge of a phone screen. The
                // margin keeps a wrapped label off the frame and leaves a one line button at the target height.
                var button = BotParts.Action(starter.Label, () => _ = part.AddStarter(starter));
                var space = Tokens.Number("DvSpace1");
                button.Content = new TextBlock { Text = starter.Label, TextWrapping = TextWrapping.Wrap, Margin = new(0, space, 0, space) };
                starters.Children.Add(button);
            }
        }

        foreach (var button in starters.Children.OfType<Button>())
        {
            button.IsEnabled = !part.Busy;
        }

        ((Button)starts.Children[0]).IsEnabled = !part.Busy;
    }

    // The field, or the one line that says why a sentence cannot be written.
    private void ShowSentence()
    {
        sentenceOffer.Shown(part.SentenceFieldShown || part.ConnectModelShown || part.SentenceOffShown);
        sentenceField.Shown(part.SentenceFieldShown);
        sentenceAdd.Shown(part.SentenceFieldShown);
        sentenceLink.Shown(part.ConnectModelShown);
        sentenceOff.Shown(part.SentenceOffShown);

        if (part.SentenceFieldShown)
        {
            sentenceField.Show(part.Sentence);
            sentenceField.Disabled = part.Busy;
            sentenceField.Error = part.Problem;
            sentenceAdd.IsEnabled = !part.Busy;
        }
        else
        {
            sentenceField.Error = null;
        }
    }

    // Add reads the field now. A click can arrive before the field's change event has updated the sentence.
    private void AddSentence()
    {
        part.TypeSentence(sentenceField.ReadValue());
        _ = part.AddSentence();
    }

    // The form is built for each rule a person starts writing or opens, and kept while they work on it.
    private void ShowForm()
    {
        if (!ReferenceEquals(shownDraft, part.Draft))
        {
            shownDraft = part.Draft;
            shownForm = part.Draft is { } draft ? new RuleForm(part, draft) : null;
        }

        if (!ReferenceEquals(shownSentence, part.SentenceDraft))
        {
            shownSentence = part.SentenceDraft;
            shownSentenceForm = part.SentenceDraft is { } sentence ? new SentenceRuleForm(part, sentence) : null;
        }

        var content = (UIElement?)shownForm ?? shownSentenceForm;

        if (!ReferenceEquals(form.Content, content))
        {
            form.Content = content;
        }

        form.Shown(content is not null);
        shownForm?.Show();
        shownSentenceForm?.Show();
    }

    private void ShowTrial()
    {
        tryFrame.Shown(part.TryShown);
        tryHint.Show(part.TryHint);
        tryCheckpoint.Show([.. RuleWords.Checkpoints.Select(choice => new ChoiceOption(choice.Value, choice.Label))], part.TryCheckpoint);
        tryTool.Shown(part.TryToolShown);

        if (part.TryToolShown)
        {
            tryTool.Show([.. part.ToolNames.Select(tool => new ChoiceOption(tool, tool))], part.TryTool ?? string.Empty);
        }

        trySample.Label = part.TrySampleLabel;
        trySample.Machine = part.TryOnTool;
        trySample.Show(part.TrySample);
        tryButton.IsEnabled = !part.Trying;
        tryProblem.Show(part.TryProblem);
        trial.Shown(part.TrialWords is not null).Show(part.TrialWords);
        leftLabel.Shown(part.Left is not null);
        left.Shown(part.Left is not null);
        leftText.Show(part.Left);
    }

    private void Change(Action change)
    {
        change();
        notify();
    }

    #endregion
}
