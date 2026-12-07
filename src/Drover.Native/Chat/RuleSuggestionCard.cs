namespace Drover.Native.Chat;

/// <summary>
/// The card DroverHand shows under a person's own message when it offers to keep a sentence as a rule. It stands
/// outside any bot bubble. While it waits, a choice of this bot or all bots, then No and Yes. After a press it is one
/// line where it stood.
/// </summary>
public sealed class RuleSuggestionCard : Grid
{
    #region Private Fields

    private readonly CardFrame frame = new(bare: false);

    private readonly TextBlock sentence = Styles.Text(null);

    private readonly TextBlock caption = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock problem = Styles.Text(null, "DvTextSecondary");

    private readonly StackPanel waiting = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly StackPanel actions = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = Tokens.Number("DvSpace2"),
    };

    private readonly SegmentedControl forWhom = new() { Label = RuleSuggestionCardViewModel.ForLabel };

    private bool drawing;

    private readonly Button no = new() { Content = "No", Kind = ButtonKind.Quiet };

    private readonly Button yes = new() { Content = "Yes" };

    private readonly Disclosure line = new() { TitleWeight = "DvWeightLabel" };

    private readonly TextBlock settledSentence = Styles.Text(null);

    private readonly TextBlock settledCaption = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock why = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock stopped = Styles.Text(null);

    private readonly TextBlock stopProblem = Styles.Text(null, "DvTextSecondary");

    private readonly Button addAfter = new() { Content = "Add it after all", Kind = ButtonKind.Quiet };

    private readonly Link openRules = new();

    private readonly Link stop = new();

    private readonly StackPanel settled = new() { Spacing = Tokens.Number("DvSpace2") };

    private RuleSuggestionCardViewModel? model;

    #endregion

    #region Constructors

    public RuleSuggestionCard()
    {
        sentence.TextWrapping = settledSentence.TextWrapping = TextWrapping.Wrap;
        caption.TextWrapping = problem.TextWrapping = settledCaption.TextWrapping = TextWrapping.Wrap;
        why.TextWrapping = stopped.TextWrapping = stopProblem.TextWrapping = TextWrapping.Wrap;
        AutomationProperties.SetAutomationId(this, "RuleSuggestionCard");
        AutomationProperties.SetAutomationId(sentence, "RuleSuggestionSentence");
        AutomationProperties.SetAutomationId(no, "RuleSuggestionNo");
        AutomationProperties.SetAutomationId(yes, "RuleSuggestionYes");
        AutomationProperties.SetAutomationId(line, "RuleSuggestionLine");
        // The buttons go disabled while an answer is sent. A disabled control would hand its focus on to the next one,
        // which scrolls the conversation and, on a phone, can focus the composer and raise the keyboard.
        no.AllowFocusWhenDisabled = yes.AllowFocusWhenDisabled = true;
        AutomationProperties.SetName(no, "No, do not add this rule");
        AutomationProperties.SetName(yes, "Yes, add this rule");
        AutomationProperties.SetLiveSetting(problem, AutomationLiveSetting.Polite);
        AutomationProperties.SetLiveSetting(line, AutomationLiveSetting.Polite);
        AutomationProperties.SetLiveSetting(stopped, AutomationLiveSetting.Polite);

        AutomationProperties.SetAutomationId(forWhom, "RuleSuggestionFor");
        forWhom.RegisterPropertyChangedCallback(SegmentedControl.ValueProperty, (_, _) =>
        {
            if (!drawing && forWhom.Value is { } value)
            {
                model?.ChooseFor(value);
            }
        });
        no.Click += async (_, _) => await Press(static card => card.No());
        yes.Click += async (_, _) => await Press(static card => card.Yes());
        addAfter.Click += async (_, _) => await Press(static card => card.AddAfterAll());
        stop.Click += async (_, _) => await Press(static card => card.StopSuggesting());

        waiting.Children.Add(sentence);
        waiting.Children.Add(caption);
        waiting.Children.Add(forWhom);
        waiting.Children.Add(problem);
        frame.Body.Content = waiting;
        actions.Children.Add(no);
        actions.Children.Add(yes);
        var row = new Grid();
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(actions, 1);
        row.Children.Add(actions);
        FlowPanel.SetFullRow(row, true);
        frame.Actions.Children.Add(row);

        settled.Children.Add(settledSentence);
        settled.Children.Add(settledCaption);
        settled.Children.Add(why);
        settled.Children.Add(addAfter);
        settled.Children.Add(openRules);
        settled.Children.Add(stop);
        settled.Children.Add(stopProblem);
        settled.Children.Add(stopped);
        line.Body = settled;
        line.Visibility = Visibility.Collapsed;
        frame.Visibility = Visibility.Collapsed;
        Children.Add(frame);
        Children.Add(line);
        Loaded += (_, _) =>
        {
            model?.PropertyChanged -= OnChanged;
            model?.PropertyChanged += OnChanged;
            Draw(announce: false);
        };
        Unloaded += (_, _) => model?.PropertyChanged -= OnChanged;
    }

    #endregion

    #region Public Methods

    /// <summary>
    /// Shows the suggestion, or nothing when the message carries none. <paramref name="open"/> opens the line, for a
    /// sample.
    /// </summary>
    public void Show(RuleSuggestionCardViewModel? next, bool open = false)
    {
        model?.PropertyChanged -= OnChanged;

        model = next;

        if (model is null)
        {
            Visibility = Visibility.Collapsed;
            return;
        }

        Visibility = Visibility.Visible;
        if (IsLoaded)
        {
            model.PropertyChanged += OnChanged;
        }
        Draw(announce: false);

        if (open)
        {
            line.Open = true;
        }
    }

    #endregion

    #region Private Methods

    private async Task Press(Func<RuleSuggestionCardViewModel, Task> act)
    {
        if (model is null)
        {
            return;
        }

        var pressed = model;
        var list = Place();
        list?.KeepThisPlace();
        try
        {
            await act(pressed);
        }
        finally
        {
            // Unloading during the request can remove the change subscription. The pressed card still draws
            // the answer, even when no further property change is coming.
            if (ReferenceEquals(model, pressed))
            {
                Draw(announce: true);
            }

            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
            {
                UpdateLayout();
                if (ReferenceEquals(model, pressed) && !pressed.ShowsButtons && Place() == list)
                {
                    line.TakeFocus();
                }

                list?.PutBack();
            });
        }
    }

    private void OnChanged(object? sender, PropertyChangedEventArgs change)
    {
        if (model is null || change.PropertyName is not (null or ""))
        {
            return;
        }

        Draw(announce: Place() is not null);
    }

    private void Draw(bool announce)
    {
        if (model is null)
        {
            return;
        }

        var buttons = model.ShowsButtons;
        frame.Visibility = Shown(buttons);
        line.Visibility = Shown(!buttons);

        if (buttons)
        {
            frame.Show(model.Header, model.Header, null, waitsForAnswer: false, noteText: null, NoteKind.Info);
            sentence.Text = model.QuotedSentence;
            caption.Text = model.Caption;
            problem.Text = model.Problem ?? string.Empty;
            problem.Visibility = Shown(model.Problem is not null);
            yes.Kind = model.YesIsPrimary ? ButtonKind.Primary : ButtonKind.Quiet;
            yes.IsEnabled = no.IsEnabled = model.ButtonsEnabled;
            drawing = true;
            if (!ReferenceEquals(forWhom.Options, model.ForChoices))
            {
                forWhom.Options = model.ForChoices;
            }

            forWhom.Value = model.ForChoice;
            forWhom.Disabled = !model.ButtonsEnabled;
            drawing = false;
        }
        else
        {
            line.Title = model.Line;
            var stoppedLine = model.StoppedLine;
            settledSentence.Text = model.QuotedSentence;
            settledSentence.Visibility = Shown(stoppedLine is null);
            settledCaption.Text = model.WhatItDoes;
            settledCaption.Visibility = Shown(model.ShowsWhatItDoes);
            why.Text = model.Why ?? string.Empty;
            why.Visibility = Shown(model.Why is not null);
            addAfter.Visibility = Shown(model.ShowsAddAfterAll);
            addAfter.Content = model.AddAfterAllLabel;
            openRules.Text = model.OpenRules;
            openRules.Address = model.RulesAddress;
            openRules.Visibility = Shown(model.Phase == RuleSuggestionPhase.Added);
            stop.Text = model.StopLabel;
            stop.Visibility = Shown(model.ShowsStop);
            stopProblem.Text = model.StopProblem ?? string.Empty;
            stopProblem.Visibility = Shown(model.StopProblem is not null);
            stopped.Text = stoppedLine ?? string.Empty;
            stopped.Visibility = Shown(stoppedLine is not null);
        }

        if (announce && model.Announcement is not null)
        {
            var host = buttons ? problem : model.StoppedLine is not null ? stopped : (FrameworkElement)line;
            AutomationProperties.SetLiveSetting(host, AutomationLiveSetting.Polite);
            var peer = FrameworkElementAutomationPeer.FromElement(host)
                ?? FrameworkElementAutomationPeer.CreatePeerForElement(host);
            peer?.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);
            model.Heard();
        }
    }

    private MessageList? Place()
    {
        for (DependencyObject? node = this; node is not null; node = VisualTreeHelper.GetParent(node))
        {
            if (node is MessageList list)
            {
                return list;
            }
        }

        return null;
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    #endregion
}
