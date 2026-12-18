namespace Drover.Native.Chat;

/// <summary>
/// One conversation with a bot: what was said, what the bot is doing, and the field to write in. It fills the
/// column it is put in: the messages scroll, the composer stays at the foot with one status line under it: what the
/// bot is doing now, and what the newest reply used. A bot's side of work handed to it has
/// a line of words where the field would be. Files dropped anywhere on it are attached to it.
/// </summary>
public sealed class ConversationPane : Grid
{
    #region Private Fields

    private readonly MessageList list = new();

    private readonly Composer composer;

    private readonly ConversationStatus status;

    private readonly ModelPicker picker = new();

    private readonly Border statusHost = new();

    private readonly TextBlock loading = Styles.Text(ConversationViewModel.LoadingHint);

    // One state for a conversation that could not be read, kept while it is read again so the button keeps the focus.
    private readonly EmptyState loadFailed = new() { HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };

    private readonly Border center = new();

    private readonly Border readBox = new();

    private readonly TextBlock readHint = Styles.Text(null);

    private ConversationViewModel? model;

    private EmptyNotice? shownMissing;

    private EmptyNotice? shownLoadFailed;

#if ANDROID || DROVER_LIVE_ACTIVITY
    private readonly RunActivity activity = new();
#endif

    private bool drawQueued;

    private bool dropping;

    #endregion

    #region Constructors

    public ConversationPane()
    {
#if ANDROID || DROVER_LIVE_ACTIVITY
        Loaded += (_, _) => UpdateStatusLabel();
        Unloaded += (_, _) => activity.Update(null, null);
#endif
        if (OperatingSystem.IsBrowser())
        {
            // A call can move the entire conversation without moving its controls inside their parents.
            // Refresh their screen coordinates after arrangement, including when the call disappears.
            var lastTop = (double?)null;
            LayoutUpdated += (_, _) =>
            {
                if (Call?.Parent is not UIElement column || !IsLoaded || ActualHeight <= 0)
                {
                    return;
                }

                // A notification moves the entire column. Rebuilding the field then loses browser focus.
                var top = TransformToVisual(column).TransformPoint(default).Y;
                var moved = lastTop is not null && lastTop != top;
                lastTop = top;
                if (moved)
                {
                    SemanticTree.PutBack(this);
                }
            };
        }

        composer = new(list.Display) { Picker = picker };
        status = new() { Picker = picker };
        SizeChanged += (_, change) =>
        {
            composer.FitHeight(change.NewSize.Height);
            if (change.PreviousSize.Width != change.NewSize.Width)
            {
                FitInsets();
            }
        };
        status.ReadingWidth = composer.MaxWidth;
        composer.RegisterPropertyChangedCallback(MaxWidthProperty, (_, _) => status.ReadingWidth = composer.MaxWidth);
        statusHost.Child = status;
        list.RunIndicator.StateLabelChanged += UpdateStatusLabel;
        list.RunIndicator.WorkChanged += UpdateStatusLabel;
        RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = GridLength.Auto });

        loading.HorizontalAlignment = HorizontalAlignment.Center;
        loading.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetLiveSetting(loading, AutomationLiveSetting.Polite);

        readBox.Child = readHint;
        readBox.BorderThickness = new(0, Tokens.Number("DvBorder"), 0, 0);
        FitInsets();
        SetRow(composer, 1);
        SetRow(readBox, 1);
        SetRow(statusHost, 2);

        Children.Add(list);
        Children.Add(center);
        Children.Add(composer);

        // The messages stand above the composer and move when it grows or shrinks, as when its words wrap onto
        // another line. A browser keeps their accessible boxes where they were until they are built again.
        composer.SizeChanged += (_, change) =>
        {
            if (change.PreviousSize.Height != change.NewSize.Height)
            {
                DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () => SemanticTree.PutBack(list));
            }
        };
        Children.Add(picker);
        Children.Add(readBox);
        Children.Add(statusHost);
        Background = Tokens.Transparent;
        AllowDrop = true;
        DragOver += Carried;
        DragLeave += (_, _) => SetDropping(false);
        Drop += async (_, dropped) => await Dropped(dropped);
        PointerEntered += (_, _) => ResetDropping();
        PointerMoved += (_, _) => ResetDropping();
        PointerPressed += (_, _) => ResetDropping();
        PointerReleased += (_, _) => ResetDropping();
        PointerWheelChanged += (_, _) => ResetDropping();
        PreviewKeyDown += (_, key) =>
        {
            if (!IsModifier(key.Key))
            {
                ResetDropping();
            }
        };
        GotFocus += (_, _) => ResetDropping();
        Unloaded += (_, _) =>
        {
            picker.Close();
            ResetDropping();
        };

        // The button stays pressable while the conversation is read again: Reload does nothing until the read ends,
        // so a second press neither asks again nor takes the focus off the way forward.
        loadFailed.Action += (_, _) => model?.Reload();

        this.WhenShownOrRethemed(Paint);
        Show();
    }

    #endregion

    #region Properties

    internal CallSurface? Call { get; init; }

    /// <summary>The conversation this shows. Reused across bot switches so the list and composer stay mounted.</summary>
    public ConversationViewModel? Model
    {
        get => model;
        set
        {
            if (ReferenceEquals(model, value))
            {
                return;
            }

            if (model is not null)
            {
                model.PropertyChanged -= Changed;
                model.Composer.PropertyChanged -= ComposerChanged;
            }

            picker.Close();
            shownMissing = null;
            shownLoadFailed = null;
            model = value;

            if (model is not null)
            {
                model.PropertyChanged += Changed;
                model.Composer.PropertyChanged += ComposerChanged;
            }

            list.Model = value?.List;
            composer.Model = value?.Composer;
            SyncDropping();
            status.Model = value?.List.Status;
            status.Composer = value is { ReadOnly: false } ? value.Composer : null;
            Show();
        }
    }

    #endregion

    #region Private Methods

    // Match the composer's phone inset so empty and read-only chrome share the same edge as the message list.
    private void FitInsets()
    {
        var phone = ActualWidth > 0 && ActualWidth < (double)Styles.Dictionary["DvBreakPhone"];
        var inline = Tokens.Number(phone ? "DvSpace2" : "DvSpace3");
        center.Padding = readBox.Padding = new(inline);
    }

    private void Changed(object? sender, System.ComponentModel.PropertyChangedEventArgs change)
    {
        if (!drawQueued)
        {
            drawQueued = true;
            DispatcherQueue.TryEnqueue(Show);
        }
    }

    private void Show()
    {
        drawQueued = false;
        var (missing, waiting, reading) = (model?.Missing ?? false, model?.Loading ?? true, model?.ReadOnly ?? false);
        var failed = model?.LoadFailed ?? false;
        var retrying = waiting && shownLoadFailed is not null;

        var listShown = !missing && !failed && !waiting;
        var waitingForAnswer = listShown && model?.Waiting is true;
        var request = waitingForAnswer
            ? model?.List.Shown.LastOrDefault(message => BotLookState.Of(message) is AvatarState.Waiting)?.Tools
                .FirstOrDefault(tool => tool.Phase is ToolPhase.WaitingForYou || tool.Takeover is { Waits: true })
            : null;
        Call?.OfferReview(model?.ThreadId, waitingForAnswer ? list : null, request);

        // The list draws what it has before it is shown, so the first frame of a loaded conversation is its messages,
        // not what the list drew while the conversation was still being read.
        if (listShown && list.Visibility is Visibility.Collapsed)
        {
            list.DrawNow();
        }

        list.Visibility = Shown(listShown);
        UpdateStatusLabel();
        center.Visibility = Shown(missing || waiting || failed);
        composer.Visibility = Shown(!missing && !reading && model is not null);
        readBox.Visibility = Shown(!missing && reading);
        readHint.Text = model?.ReadHint ?? string.Empty;
        statusHost.Visibility = Shown(!missing && model is not null);
        composer.ModelPickerInMenu = model?.List.Status.Enabled is false;

        if (missing)
        {
            shownLoadFailed = null;
            if (model!.MissingNotice != shownMissing)
            {
                var notice = shownMissing = model.MissingNotice;
                center.Child = new EmptyState
                {
                    Title = notice.Title,
                    Cause = notice.Cause,
                    ActionLabel = notice.ActionLabel,
                    ActionHref = notice.ActionHref,
                    HorizontalAlignment = HorizontalAlignment.Center,
                    VerticalAlignment = VerticalAlignment.Center,
                };
            }
        }
        else if (failed || retrying)
        {
            if (failed && model!.LoadFailedNotice != shownLoadFailed)
            {
                shownLoadFailed = model.LoadFailedNotice;
                loadFailed.ActionLabel = shownLoadFailed.ActionLabel;
                loadFailed.ActionHref = shownLoadFailed.ActionHref;
            }

            // While the read is on its way the loading line takes the place of the failure words. The state and its
            // button stay, so a second failure with a new sentence does not move the person's place.
            loadFailed.Title = retrying ? null : shownLoadFailed!.Title;
            loadFailed.Cause = retrying ? ConversationViewModel.LoadingHint : shownLoadFailed!.Cause;
            if (!ReferenceEquals(center.Child, loadFailed))
            {
                center.Child = loadFailed;
            }
        }
        else
        {
            shownMissing = null;
            shownLoadFailed = null;
            if (!ReferenceEquals(center.Child, loading))
            {
                center.Child = loading;
            }
        }

        if (model is not { AcceptsFiles: true })
        {
            SetDropping(false);
        }
    }

    private void UpdateStatusLabel()
    {
        var shown = list.Visibility is Visibility.Visible;
#if ANDROID || DROVER_LIVE_ACTIVITY
        activity.Update(model?.ThreadId, shown && IsLoaded && model is { ReadOnly: false, Working: true }
            ? model.List.Live.Edge : null);
#endif
        status.LiveStateLabel = shown ? list.RunIndicator.StateLabel : null;
        status.FinishedRun = shown && list.RunIndicator.Work.EndedAt is not null ? list.RunIndicator.Work : null;
    }

    // Files held over the conversation, its messages as much as its field: the composer's frame and a line of words say
    // it will take them. Anything else, or a conversation that cannot take files now, is refused, the cursor says so,
    // and the line goes if it was shown.
    private void Carried(object sender, DragEventArgs held)
    {
        var takes = Takes(held.DataView);
        held.AcceptedOperation = takes
            ? Windows.ApplicationModel.DataTransfer.DataPackageOperation.Copy
            : Windows.ApplicationModel.DataTransfer.DataPackageOperation.None;
        SetDropping(takes);
    }

    // The same check as while the files were held: a drop can come without a hover that was accepted, or the
    // conversation can stop taking files between hover and release. Such a drop attaches nothing.
    private async Task Dropped(DragEventArgs dropped)
    {
        SetDropping(false);

        if (!Takes(dropped.DataView))
        {
            dropped.AcceptedOperation = Windows.ApplicationModel.DataTransfer.DataPackageOperation.None;
            return;
        }

        await composer.TakeDropped(dropped.DataView);
    }

    // While files are held over the conversation, hit-testing stays on this pane rather than its scrolling children.
    // Otherwise a layout or scroll pass between drag-over and drop can place a different child under the pointer, and
    // the platform finishes the drag without raising Drop or DragLeave on this pane, leaving the drop line on screen.
    private void SetDropping(bool value)
    {
        composer.ShowDropping(value);
        SyncDropping();
    }

    // A drag cancelled with Escape or outside the viewport can end without a DragLeave or Drop from the platform.
    // Any non-drag interaction with the pane clears the dropping state and restores hit-testing on its children.
    private void ResetDropping()
    {
        if (dropping || (model?.Composer.Dropping ?? false))
        {
            model?.Composer.CancelDropping();
            SetDropping(false);
        }
    }

    private void ComposerChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs change)
    {
        if (string.IsNullOrEmpty(change.PropertyName) || change.PropertyName == nameof(ComposerViewModel.Dropping))
        {
            SyncDropping();
        }
    }

    private void SyncDropping()
    {
        var active = model?.Composer.Dropping ?? false;

        if (dropping == active)
        {
            return;
        }

        dropping = active;
        var interactive = !active;
        list.IsHitTestVisible = interactive;
        center.IsHitTestVisible = interactive;
        composer.IsHitTestVisible = interactive;
        readBox.IsHitTestVisible = interactive;
    }

    private static bool IsModifier(VirtualKey key) => key is
        VirtualKey.Shift or VirtualKey.LeftShift or VirtualKey.RightShift
        or VirtualKey.Control or VirtualKey.LeftControl or VirtualKey.RightControl
        or VirtualKey.Menu or VirtualKey.LeftMenu or VirtualKey.RightMenu
        or VirtualKey.LeftWindows or VirtualKey.RightWindows;

    // A drop is taken only when it carries files and the conversation takes files now. A picture dragged with no file
    // behind it is not one.
    private bool Takes(Windows.ApplicationModel.DataTransfer.DataPackageView carried) =>
        model is { AcceptsFiles: true }
        && carried.Contains(Windows.ApplicationModel.DataTransfer.StandardDataFormats.StorageItems);

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    private void Paint()
    {
        loading.Foreground = readHint.Foreground = Tokens.Brush(this, "DvText2");
        readBox.BorderBrush = Tokens.Brush(this, "DvLine");
    }

    #endregion
}
