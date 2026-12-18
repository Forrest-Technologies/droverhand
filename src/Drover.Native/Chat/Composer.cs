namespace Drover.Native.Chat;

/// <summary>
/// A full-width draft above its actions. The desktop shortcut sends. On a touch keyboard Enter breaks
/// the line. The field grows to a limit, then scrolls. Attach, paste and drop share the same tray.
/// While the bot works, Stop stands where Send was and the preferred busy action appears beside it.
/// </summary>
public sealed class Composer : Grid
{
    #region Private Fields

    private readonly ConversationDisplaySettings? display;

    private readonly StackPanel column = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly ScrollViewer extras = new()
    {
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollMode = ScrollMode.Disabled,
        IsTabStop = false,
        Visibility = Visibility.Collapsed,
    };

    private readonly AttachmentTray tray = new();

    private readonly QuoteAbove quote = new() { Draft = true };

    private readonly IconButton removeQuote = new() { Icon = IconName.Close, Label = "Remove quote" };

    private readonly Grid quoteRow = new() { Visibility = Visibility.Collapsed };

    private readonly MenuItem queue = MenuItem.Marked(IconName.Conversation, "Queue message");

    private readonly MenuItem steer = MenuItem.Marked(IconName.Send, "Steer now");

    private const int HoldMilliseconds = 600;

    private long? pressedAt;

    private readonly MenuItem attach = MenuItem.Marked(IconName.Attach, "Attach file");

    private readonly MenuItem media = MenuItem.Marked(IconName.Camera, "Add photo or video");

    private readonly MenuItem pickModel = MenuItem.Marked(IconName.Model, ComposerViewModel.ModelLabel, opensFlyout: true);

    private readonly Facet frame = new();

    private readonly Grid row = new();

    private readonly IconButton more = new()
    {
        Icon = IconName.Plus,
        Label = "More options",
        VerticalAlignment = VerticalAlignment.Bottom,
    };

    private readonly Menu options = new()
    {
        Label = "Message options",
        Placement = FlyoutPlacementMode.TopEdgeAlignedLeft,
    };

    private readonly TextBox field = new()
    {
        Template = Styles.Template("DvTextBoxTemplate"),
        AcceptsReturn = true,
        TextWrapping = TextWrapping.Wrap,
        UseSystemFocusVisuals = false,
        VerticalAlignment = VerticalAlignment.Bottom,
    };

    private readonly TextBlock placeholder = Styles.Text(null);

    private readonly Grid fieldBox = new();

    private readonly Icon sendMark;

    private readonly Button stop = new() { VerticalAlignment = VerticalAlignment.Bottom };

    private readonly Button alternateSend = new()
    {
        VerticalAlignment = VerticalAlignment.Bottom,
        Visibility = Visibility.Collapsed,
    };

    private readonly Button send = new() { Kind = ButtonKind.Primary, VerticalAlignment = VerticalAlignment.Bottom };

    // Saying a message: the microphone, which is Stop while it records, the way to throw the recording away, and
    // beside them the time recorded. While the recording is being written down, say so above the draft.
    private readonly PlainButton microphone = new() { VerticalAlignment = VerticalAlignment.Bottom };

    private readonly PlainButton discard = new() { VerticalAlignment = VerticalAlignment.Bottom };

    private readonly TextBlock voiceStatus = Styles.Text(null, "DvTextLabel");

    private readonly TextBlock writing = Styles.Text(VoiceWords.WritingItDown, "DvTextCaption");

    private readonly SpokenWords spoken = new();

    private readonly VoiceComposerViewModel voice;

    private readonly Icon microphoneMark;

    private readonly TextBlock dropNote = Styles.Text("Drop the files to attach them.", "DvTextLabel");

    private ComposerViewModel? model;

    private bool fieldFocused;

    private bool focusWithin;

    private bool focusWanted;

    private bool modelPickerInMenu;

    #endregion

    #region Constructors

    public Composer(ConversationDisplaySettings? display = null)
    {
        this.display = display;
        ApplyWidth();

        voice = Pieces.Make<VoiceComposerViewModel>(this);
        options.Items.Add(media);
        options.Items.Add(attach);
        IconOnly(stop, IconName.Stop, StopLabel);
        sendMark = IconOnly(send, IconName.Send, SendLabel);
        if (Targets.IsCoarse)
        {
            // Moving focus on touch-down hides the keyboard and moves the control before the finger lifts. On a
            // foldable phone that also resizes the safe area, the control leaves the finger before Click can fire.
            alternateSend.AllowFocusOnInteraction = false;
            send.AllowFocusOnInteraction = false;
            stop.AllowFocusOnInteraction = false;
            more.AllowFocusOnInteraction = false;
            microphone.AllowFocusOnInteraction = false;
            discard.AllowFocusOnInteraction = false;
            removeQuote.AllowFocusOnInteraction = false;
        }

        microphoneMark = IconOnly(microphone, IconName.Microphone, VoiceWords.Record);
        IconOnly(discard, IconName.Close, VoiceWords.DiscardRecording);
        AutomationProperties.SetAutomationId(microphone, "ComposerMicrophone");
        AutomationProperties.SetAutomationId(discard, "ComposerDiscardRecording");
        AutomationProperties.SetName(this, "Message composer");
        AutomationProperties.SetName(frame, "Write a message");
        AutomationProperties.SetAutomationId(field, "ComposerField");
        AutomationProperties.SetAutomationId(send, "ComposerSend");
        AutomationProperties.SetAutomationId(alternateSend, "ComposerAlternateSend");
        AutomationProperties.SetAutomationId(stop, "ComposerStop");
        AutomationProperties.SetAutomationId(attach, "ComposerAttach");
        AutomationProperties.SetAutomationId(media, "ComposerMedia");
        AutomationProperties.SetAutomationId(more, "ComposerMore");

        BuildField();
        BuildRow();

        dropNote.Visibility = Visibility.Collapsed;
        quoteRow.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        quoteRow.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(removeQuote, 1);
        quoteRow.Children.Add(quote);
        quoteRow.Children.Add(removeQuote);
        removeQuote.Click += (_, _) => model?.RemoveQuote();
        extras.Content = new StackPanel
        {
            Spacing = Tokens.Number("DvSpace1"),
            Children = { quoteRow, tray },
        };
        column.Children.Add(extras);
        writing.Visibility = Visibility.Collapsed;
        column.Children.Add(writing);
        column.Children.Add(frame);
        column.Children.Add(dropNote);
        Children.Add(column);
        Children.Add(spoken);

        more.Click += (_, _) => options.OpenAt(more);
        attach.Selected += async (_, _) => await Pick(PickedFiles.Choose);
        media.Selected += async (_, _) => await Pick(PickedFiles.ChooseMedia);
        pickModel.Selected += (_, _) =>
        {
            if (model is { } shown)
            {
                Picker?.Open(more, shown.Picker, ComposerViewModel.ModelLabel, FlyoutPlacementMode.TopEdgeAlignedLeft);
            }
        };
        stop.Click += async (_, _) => await (model?.Cancel() ?? Task.CompletedTask);
        send.AddHandler(PointerPressedEvent, new PointerEventHandler((_, _) =>
            pressedAt = Environment.TickCount64), handledEventsToo: true);
        send.AddHandler(PointerCanceledEvent, new PointerEventHandler((_, _) => pressedAt = null), handledEventsToo: true);
        send.KeyDown += (_, _) => pressedAt = null;
        send.Click += async (_, _) =>
        {
            var held = pressedAt is { } start && Environment.TickCount64 - start >= HoldMilliseconds;
            pressedAt = null;
            await Send(held);
        };
        alternateSend.Click += async (_, _) => await Send(alternate: true);
        steer.Selected += async (_, _) => await Send(alternate: true);
        queue.Selected += async (_, _) => await Send(alternate: true);
        tray.Remove += async (_, id) => await (model?.Remove(id) ?? Task.CompletedTask);
        microphone.Click += async (_, _) => await voice.Press();
        discard.Click += async (_, _) => await voice.Discard();
        voice.PropertyChanged += Changed;

        Loaded += async (_, _) =>
        {
            if (display is not null)
            {
                display.PropertyChanged += DisplayChanged;
                ApplyWidth();
            }

            PlatformPaste.Join(this);
            await voice.Open();
        };
        Unloaded += async (_, _) =>
        {
            display?.PropertyChanged -= DisplayChanged;
            PlatformPaste.Leave(this);
            await voice.Leave();
        };

        frame.GotFocus += (_, _) => SetWithin(true);
        frame.LostFocus += (_, _) => SetWithin(false);
        SizeChanged += (_, _) => Fit();
        this.WhenShownOrRethemed(Paint);
        Show();
    }

    #endregion

    #region Properties

    /// <summary>What the composer shows and whom it tells: set by the conversation it belongs to.</summary>
    public ComposerViewModel? Model
    {
        get => model;
        set
        {
            if (model is not null)
            {
                model.PropertyChanged -= Changed;
                model.FocusRequested -= TakeFocus;
            }

            model = value;
            voice.OnWritten = model is null ? null : model.Dictate;

            // A recording that came to nothing is said the way a file that could not be attached is: once, in a toast.
            voice.OnFailed = model is null ? null : words => model.Notify(words, ToastKind.Error);

            if (model is not null)
            {
                model.PropertyChanged += Changed;
                model.FocusRequested += TakeFocus;
            }

            Show();
        }
    }

    internal ModelPicker? Picker { get; init; }

    internal bool ModelPickerInMenu
    {
        get => modelPickerInMenu;
        set
        {
            if (modelPickerInMenu != value)
            {
                modelPickerInMenu = value;
                ShowMenu();
            }
        }
    }

    /// <summary>
    /// The conversation a paste in a browser goes to, asked while the paste happens: this one when its field has the
    /// cursor and it takes files, or none.
    /// </summary>
    internal ComposerViewModel? PasteDestination => fieldFocused && model is { TakesFiles: true } ? model : null;

    #endregion

    #region Public Methods

    // The pane already accounts for the keyboard, a call, and the window's safe area. Keep Send below
    // the draft as that space shrinks. A long draft and a long set of attachments scroll independently.
    internal void FitHeight(double height)
    {
        var line = field.FontSize * Tokens.Number("DvLeadingText");
        var limit = (Tokens.Number("DvComposerLines") * line) + field.Padding.Top + field.Padding.Bottom;
        field.MaxHeight = Math.Clamp((height - Targets.Minimum) / 3, Targets.Minimum, limit);
        extras.MaxHeight = Math.Max(Targets.Minimum, (height - Targets.Minimum) / 4);
    }

    /// <summary>Puts the cursor in the message field. It waits its turn, so it comes after whatever moved the focus just now.</summary>
    public void TakeFocus()
    {
        focusWanted = true;
        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, FocusField);
    }

    /// <summary>
    /// The frame takes the focus edge and the line of words says it will take the files held over the conversation.
    /// </summary>
    public void ShowDropping(bool value)
    {
        if (model is { } shown)
        {
            shown.ShowDropping(value);
            return;
        }

        dropNote.Visibility = Visibility.Collapsed;
        Paint();
    }

    /// <summary>Takes the files dropped on the conversation. What cannot be taken is said in one sentence.</summary>
    public async Task TakeDropped(Windows.ApplicationModel.DataTransfer.DataPackageView dropped)
    {
        ShowDropping(false);

        if (model is { } shown)
        {
            await shown.TakeDropped(() => PickedFiles.Dropped(dropped), Log.For<Composer>());
        }
    }

    #endregion

    #region Building

    private void BuildField()
    {
        var size = Tokens.Number("DvText14");
        var block = Tokens.Number(Targets.IsCoarse ? "DvSpace2" : "DvSpace1");
        var inline = Tokens.Number("DvSpace2");
        var inside = new Thickness(inline, block, inline, block);

        field.Padding = inside;
        field.FontFamily = Tokens.FontUi;
        field.FontSize = placeholder.FontSize = size;
        field.MinHeight = Targets.Minimum;
        FitHeight(double.PositiveInfinity);
        ScrollViewer.SetVerticalScrollBarVisibility(field, ScrollBarVisibility.Auto);
        field.TextChanged += (_, _) => Typed();
        field.PreviewKeyDown += Pressed;
        field.Paste += async (_, pasted) => await Pasted(pasted);
        field.Loaded += (_, _) => DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, FocusField);
        field.GotFocus += (_, _) => SetFieldFocused(true);
        field.StaysWherePressed();
        field.LostFocus += (_, _) => SetFieldFocused(false);

        placeholder.Margin = inside;
        placeholder.IsHitTestVisible = false;
        placeholder.VerticalAlignment = VerticalAlignment.Center;
        placeholder.TextWrapping = TextWrapping.NoWrap;
        placeholder.TextTrimming = TextTrimming.CharacterEllipsis;
        AutomationProperties.SetAccessibilityView(placeholder, AccessibilityView.Raw);

        // The frame's edge shows the focus for the field inside it.
        fieldBox.Children.Add(field);
        fieldBox.Children.Add(placeholder);
    }

    private void BuildRow()
    {
        // Stop owns the trailing position throughout a run, even as Queue or Steer appears.
        row.RowDefinitions.Add(new() { Height = GridLength.Auto });
        row.RowDefinitions.Add(new() { Height = GridLength.Auto });
        FrameworkElement[] actions = [more, discard, voiceStatus, microphone, alternateSend, send, stop];
        SetColumnSpan(fieldBox, actions.Length);
        row.Children.Add(fieldBox);
        for (var index = 0; index < actions.Length; index++)
        {
            var action = actions[index];
            var width = action == voiceStatus ? new GridLength(1, GridUnitType.Star) : GridLength.Auto;
            row.ColumnDefinitions.Add(new() { Width = width });
            if (action != more)
            {
                action.Margin = new(Tokens.Number("DvSpace1"), 0, 0, 0);
            }

            SetRow(action, 1);
            SetColumn(action, index);
            row.Children.Add(action);
        }

        voiceStatus.HorizontalAlignment = HorizontalAlignment.Left;
        voiceStatus.VerticalAlignment = VerticalAlignment.Bottom;
        voiceStatus.TextTrimming = TextTrimming.CharacterEllipsis;
        voiceStatus.TextWrapping = TextWrapping.NoWrap;
        discard.Visibility = microphone.Visibility = voiceStatus.Visibility = Visibility.Collapsed;

        frame.Padding = new(Tokens.Number("DvSpace1"));
        frame.Children.Add(row);
    }

    // The icon takes the color of the button's words. Its label is its accessible name and its tooltip.
    private static Icon IconOnly(Pressable button, IconName icon, string label)
    {
        var mark = new Icon
        {
            NameOfIcon = icon,
            Size = (int)Tokens.Number("DvIcon20"),
            VerticalAlignment = VerticalAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Center,
        };
        button.Content = mark;
        button.Padding = new(0);
        button.Width = button.Height = Targets.Minimum;
        AutomationProperties.SetName(button, label);
        ToolTipService.SetToolTip(button, label);
        button.RegisterPropertyChangedCallback(Control.ForegroundProperty, (_, _) => mark.Foreground = button.Foreground);
        return mark;
    }

    #endregion

    #region Showing

    private void DisplayChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs change)
    {
        if (change.PropertyName is nameof(ConversationDisplaySettings.Width))
        {
            ApplyWidth();
        }
        else if (change.PropertyName is nameof(ConversationDisplaySettings.WhileWorking))
        {
            Show();
        }
    }

    private void ApplyWidth() =>
        MaxWidth = ConversationMeasure.For(display?.Width ?? ChatWidth.Standard);

    private void Changed(object? sender, System.ComponentModel.PropertyChangedEventArgs change) => Show();

    private void Show()
    {
        var shown = model;

        ShowVoice(shown);
        ShowMenu();

        if (shown is null)
        {
            dropNote.Visibility = Visibility.Collapsed;
            Paint();
            return;
        }

        if (field.Text != shown.Text)
        {
            field.Text = shown.Text;
            field.SelectionStart = field.Text.Length;
        }

        quoteRow.Visibility = shown.Quote is null ? Visibility.Collapsed : Visibility.Visible;
        quote.Show(shown.Quote is { } source ? source with { Reachable = false } : null, shown.BotName);
        field.IsEnabled = !shown.Disabled;
        placeholder.Text = shown.Placeholder;
        placeholder.Visibility = field.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        AutomationProperties.SetName(field, shown.FieldName);
        AutomationProperties.SetHelpText(field, shown.FieldDescription);

        tray.BotName = shown.BotName;
        tray.Items = shown.Attachments;
        var showExtras = shown.Quote is not null || shown.Attachments.Count > 0;
        var opening = showExtras && extras.Visibility is Visibility.Collapsed;
        extras.Visibility = showExtras ? Visibility.Visible : Visibility.Collapsed;
        if (opening && OperatingSystem.IsBrowser())
        {
            // Uno can leave this scroll viewer hidden after the last attachment was removed.
            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low,
                () => SemanticTree.PutBack(extras));
        }

        stop.Visibility = shown.ShowsStop ? Visibility.Visible : Visibility.Collapsed;
        send.Visibility = shown.ShowsSend && voice.Phase is VoicePhase.Idle ? Visibility.Visible : Visibility.Collapsed;
        send.IsEnabled = shown.CanSend;
        dropNote.Visibility = shown.Dropping ? Visibility.Visible : Visibility.Collapsed;
        Fit();
        Paint();
    }

    // The microphone exists only where something can listen. While it records it is Stop, with the time beside it
    // and the way to throw the recording away; while the words are written down, it waits and says so.
    private void ShowVoice(ComposerViewModel? shown)
    {
        var listens = shown is not null && voice.Shows;
        var busy = listens && voice.Phase is not VoicePhase.Idle;
        var recording = voice.Phase is VoicePhase.Recording;
        microphone.Visibility = listens ? Visibility.Visible : Visibility.Collapsed;
        microphone.IsEnabled = shown is { Disabled: false } && voice.Phase is not VoicePhase.Writing;
        microphoneMark.NameOfIcon = recording ? IconName.Stop : IconName.Microphone;
        AutomationProperties.SetName(microphone, voice.ButtonLabel);
        ToolTipService.SetToolTip(microphone, voice.ButtonLabel);
        discard.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
        // The browser builds a text node when the timer becomes visible. Wait for the first
        // reading so a pending microphone permission cannot leave a permanently empty node.
        voiceStatus.Text = $"{VoiceWords.Recording} {voice.Elapsed}";
        AutomationProperties.SetName(voiceStatus, voiceStatus.Text);
        voiceStatus.Visibility = listens && recording && voice.Elapsed.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        writing.Visibility = listens && voice.Phase is VoicePhase.Writing ? Visibility.Visible : Visibility.Collapsed;
        var bottomMargin = (Targets.Minimum - voiceStatus.LineHeight) / 2;
        voiceStatus.Margin = new(voiceStatus.Margin.Left, 0, 0, bottomMargin);
        spoken.Say(listens ? voice.Announcement : null);
    }

    private void ShowMenu()
    {
        attach.IsEnabled = media.IsEnabled = model?.TakesFiles is true;
        var offersModel = modelPickerInMenu && Picker is not null && model is not null && ModelPicker.Offers(model);
        pickModel.IsEnabled = model is { Disabled: false };

        if (offersModel && !options.Items.Contains(pickModel))
        {
            options.Items.Add(pickModel);
        }
        else if (!offersModel)
        {
            options.Items.Remove(pickModel);
        }

        var running = model?.Running is true;
        var steerFirst = display?.WhileWorking is BusySend.Steer;
        var alternateItem = steerFirst ? queue : steer;
        options.Items.Remove(steerFirst ? steer : queue);
        if (running && !options.Items.Contains(alternateItem))
        {
            options.Items.Add(alternateItem);
        }
        else if (!running)
        {
            options.Items.Remove(alternateItem);
        }

        alternateItem.IsEnabled = running && model?.CanSend is true && voice.Phase is VoicePhase.Idle;
        alternateSend.Visibility = alternateItem.IsEnabled ? Visibility.Visible : Visibility.Collapsed;
        more.IsEnabled = attach.IsEnabled || (offersModel && pickModel.IsEnabled) || alternateItem.IsEnabled;
        var action = !running ? SendLabel : steerFirst ? "Steer" : "Queue";
        if (AutomationProperties.GetName(send) != action)
        {
            var other = steerFirst ? "Queue" : "Steer";
            alternateSend.Content = other;
            AutomationProperties.SetName(alternateSend, other);
            ToolTipService.SetToolTip(alternateSend, steerFirst ? "Queue message" : "Steer now");
            send.Content = running ? action : sendMark;
            send.Width = running ? double.NaN : Targets.Minimum;
            alternateSend.Padding = send.Padding = running ? Tokens.Space("DvSpace2", "DvSpace1") : new(0);
            AutomationProperties.SetName(send, action);
        }

        var hint = !running ? SendLabel
            : steerFirst ? "Steer now. Hold to queue." : "Queue message. Hold to steer now.";
        ToolTipService.SetToolTip(send, hint);
        AutomationProperties.SetHelpText(send, hint);
    }

    // A phone keeps the composer close to the screen's edges and its buttons close together, so the words get the room.
    private void Fit()
    {
        var phone = ActualWidth > 0 && ActualWidth < (double)Styles.Dictionary["DvBreakPhone"];
        var inline = Tokens.Number(phone ? "DvSpace2" : "DvSpace3");
        var block = Tokens.Number("DvSpace1");
        column.Padding = new(inline, block, inline, block);
    }

    private void Paint()
    {
        frame.Fill = Tokens.Brush(this, "DvBg1");
        frame.Edge = Tokens.Brush(this, model?.Dropping is true || focusWithin ? Tokens.Focus : "DvEdge");
        field.Foreground = Tokens.Brush(this, model?.Disabled is true ? "DvText3" : "DvText");
        placeholder.Foreground = Tokens.Brush(this, "DvText3");
        dropNote.Foreground = voiceStatus.Foreground = Tokens.Brush(this, "DvText2");
    }

    private void SetFieldFocused(bool value) => fieldFocused = value;

    private void SetWithin(bool value)
    {
        focusWithin = value;
        Paint();
    }

    // The field may be between two pages when the cursor is asked for: then it takes the cursor once it is shown.
    private void FocusField()
    {
        if (focusWanted && field.IsLoaded && field.Focus(FocusState.Programmatic))
        {
            focusWanted = false;
        }
    }

    #endregion

    #region Writing And Sending

    private void Typed()
    {
        placeholder.Visibility = field.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;

        if (model is not null && model.Text != field.Text)
        {
            model.Text = field.Text;
        }
    }

    // The person's chosen desktop gesture sends. On a touch keyboard Enter always breaks the line and Send sends.
    private async void Pressed(object sender, KeyRoutedEventArgs key)
    {
        if (key.Key is VirtualKey.Escape && model?.Escape() is true)
        {
            key.Handled = true;
            return;
        }

        if (key.Key is not VirtualKey.Enter || !SendShortcuts.Sends(
            display?.SendShortcut ?? SendShortcut.Enter,
            Targets.IsCoarse,
            Down(VirtualKey.Shift),
            Down(VirtualKey.Control),
            Down(VirtualKey.LeftWindows) || Down(VirtualKey.RightWindows),
            Down(VirtualKey.Menu)))
        {
            return;
        }

        key.Handled = true;
        await Send();
    }

    private static bool Down(VirtualKey key) =>
        Microsoft.UI.Input.InputKeyboardSource.GetKeyStateForCurrentThread(key)
            .HasFlag(Windows.UI.Core.CoreVirtualKeyStates.Down);

    private async Task Send(bool alternate = false)
    {
        // The change event for the last letters can still be on its way when Send arrives.
        Typed();
        if (model is null)
        {
            return;
        }

        if (!alternate)
        {
            await model.Send();
        }
        else if (model.Running && voice.Phase is VoicePhase.Idle)
        {
            await (display?.WhileWorking is BusySend.Steer ? model.Queue() : model.Steer());
        }
    }

    #endregion

    #region Taking Files

    private async Task Pick(Func<Task<HandedFiles>> choose)
    {
        if (model is not { } shown)
        {
            return;
        }

        HandedFiles chosen;
        try
        {
            chosen = await choose();
        }
        catch (Exception exception) when (exception is not OutOfMemoryException)
        {
            // A device with no file chooser, or one that fails: the composer stays as it was, and the log says why.
            Log.For<Composer>().LogError(exception, "The device's file chooser could not be opened");
            shown.Notify(FileWords.ChooserFailed, ToastKind.Error);
            return;
        }

        await shown.Hand(chosen);
    }

    // The field is told whether to paste before the first wait, so what the clipboard holds is looked at at once. In
    // a browser the page's paste event brings files and pictures instead (PlatformPaste), and this leaves it alone.
    private async Task Pasted(TextControlPasteEventArgs pasted)
    {
        if (OperatingSystem.IsBrowser() || model is not { } shown)
        {
            return;
        }

        Windows.ApplicationModel.DataTransfer.DataPackageView? carried = null;
        var logger = Log.For<Composer>();

        if (shown.Pasting(Look, logger) && carried is { } held)
        {
            pasted.Handled = true;
            await shown.TakePasted(() => PickedFiles.Pasted(held), logger);
        }

        ClipboardHolds Look()
        {
            carried = Windows.ApplicationModel.DataTransfer.Clipboard.GetContent();
            return PickedFiles.Holds(carried);
        }
    }

    #endregion

    #region Fixed Words

    public const string SendLabel = "Send";

    public const string StopLabel = "Stop";

    #endregion
}
