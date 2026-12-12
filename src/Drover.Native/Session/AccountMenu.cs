namespace Drover.Native.Session;

/// <summary>
/// The account menu: the way to the appearance choices, the ways to the settings screens, what the app is, and
/// signing out. In the bar it carries the person's name; compact, in a phone's dock, it is an icon over the word
/// "Account".
/// </summary>
public sealed class AccountMenu : Grid
{
    #region Private Fields

    private readonly AccountMenuViewModel model = ActivatorUtilities.CreateInstance<AccountMenuViewModel>(((App)Application.Current).Services);

    private readonly Menu menu = new();

    // Dialogs are constructed lazily on first open so every page bar and phone dock avoids building unused overlays.
    private Dialog? notifications;

    private Dialog? updates;

    private TextBlock? updateDetail;

    private Switch? updateChecks;

    private Button? checkUpdate;

    private Button? installUpdate;

    private bool refreshingUpdates;

    private Dialog? about;

    private (bool Git, bool Updates, string UpdatesLabel, bool Status)? itemsShown;

    private bool shapedForDock;

    #endregion

    #region Constructors

    public AccountMenu()
    {
        Children.Add(menu);
        model.PropertyChanged += (_, _) => Show();
        Unloaded += (_, _) => model.Dispose();
        this.WhenShownOrRethemed(Show);
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty CompactProperty =
        Dp.Register<AccountMenu, bool>(nameof(Compact), false, menu => menu.model.Compact = menu.Compact);

    /// <summary>For a phone's dock: an icon over the word, in place of the person's name on a button.</summary>
    public bool Compact
    {
        get => (bool)GetValue(CompactProperty);
        set => SetValue(CompactProperty, value);
    }

    #endregion

    #region Public Methods

    internal void FitLabel(double width) => menu.ConstrainLabel(width);

    /// <summary>
    /// Puts the focus on the menu's button, when the menu is showing: where it belongs after the appearance choices,
    /// which the shell shows over the screen, have closed. The ring shows only when the keyboard closed them.
    /// </summary>
    public bool FocusTrigger(FocusState closedWith) => menu.Trigger.Focus(closedWith);

    #endregion

    #region Private Methods

    private void Show()
    {
        menu.InDock = Compact;
        menu.Label = model.Label;
        menu.AccessibleLabel = model.AccessibleLabel;
        menu.TriggerIcon = Compact ? IconName.Account : null;
        menu.HorizontalAlignment = Compact ? HorizontalAlignment.Stretch : HorizontalAlignment.Left;
        ShowNotifications();
        ShowUpdates();
        ShowAbout();

        if (Compact && !shapedForDock)
        {
            shapedForDock = true;
            ShapeForDock();
        }

        var itemsKey = (model.ShowsGit, model.ShowsUpdates, model.UpdatesLabel, model.ShowsStatus);
        if (itemsShown == itemsKey)
        {
            return;
        }

        itemsShown = itemsKey;
        menu.Items.Clear();

        // The shell shows the choices, over whichever screen is open, because a choice makes the screen again.
        // Everyone reads usage: a member reads their own runs, an owner or admin the whole space.
        List<(string Label, IconName Icon, Action Choose)> choices =
        [
            ("About DroverHand", IconName.Info, model.OpenAbout),
            ("Appearance", IconName.Settings, model.OpenAppearance),
            (ApprovalsViewModel.ScreenTitle, IconName.Check, () => model.Open(Addresses.Approvals)),
            (BotDefaultsViewModel.ScreenTitle, IconName.Crew, () => model.Open(Addresses.BotDefaults)),
            (ComputersViewModel.ScreenTitle, IconName.Screen, () => model.Open(Addresses.Computers)),
            ("Extensions", IconName.Box, () => model.Open(Addresses.Extensions)),
            (InstructionsViewModel.ScreenTitle, IconName.File, () => model.Open(Addresses.Instructions)),
            ("Models", IconName.Model, () => model.Open(Addresses.Models)),
            ("Notifications", IconName.Speaker, model.OpenNotifications),
            (RoutinesPageViewModel.Heading, IconName.Regenerate, () => model.Open(Addresses.Routines)),
            (RulesViewModel.ScreenTitle, IconName.StateDone, () => model.Open(Addresses.Rules)),
            ("Usage", IconName.StateDoing, () => model.Open(Addresses.Usage)),
            (VoiceWords.PageTitle, IconName.Microphone, () => model.Open(Addresses.Voice)),
        ];

        if (model.ShowsGit)
        {
            choices.Add((GitViewModel.ScreenTitle, IconName.Command, () => model.Open(Addresses.Git)));
        }

        if (model.ShowsUpdates)
        {
            choices.Add((model.UpdatesLabel, IconName.Download, model.OpenUpdates));
        }

        if (model.ShowsStatus)
        {
            choices.Add(("Status", IconName.Radio, () => model.Open(Addresses.Status)));
        }

        // The choices are in the order of the alphabet, so one is found by its name. Signing out ends the session
        // and stays last.
        foreach (var (label, icon, choose) in choices.OrderBy(choice => choice.Label, StringComparer.CurrentCultureIgnoreCase))
        {
            menu.Items.Add(Item(label, icon, choose));
        }

        menu.Items.Add(Item("Sign out", IconName.ExternalLink, () => _ = model.SignOut()));
    }

    // The control is made each time the dialog opens, so the device is asked afresh, and let go when it closes.
    private void ShowNotifications()
    {
        if (!model.NotificationsOpen && notifications is null)
        {
            return;
        }

        if (notifications is null)
        {
            notifications = new() { Title = "Notifications on this device" };
            notifications.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) => NotificationsChanged());
            Children.Add(notifications);
        }

        if (model.NotificationsOpen && !notifications.Open)
        {
            notifications.Body = new DevicePush { TitleHidden = true };
        }

        notifications.Open = model.NotificationsOpen;

        if (!model.NotificationsOpen)
        {
            notifications.Body = null;
        }
    }

    private void ShowUpdates()
    {
        if (!model.ShowsUpdates || (!model.UpdatesOpen && updates is null))
        {
            return;
        }

        if (updates is null)
        {
            updates = new Dialog();
            updateDetail = Styles.Text(null, "DvTextParagraph");
            updateChecks = new Switch { Label = "Check for desktop updates" };
            checkUpdate = new Button { Content = "Check now" };
            installUpdate = new Button { Content = model.InstallLabel, Kind = ButtonKind.Primary };
            updates.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) => UpdatesChanged());
            updateChecks.RegisterPropertyChangedCallback(Switch.ValueProperty, (_, _) => UpdateChecksChanged());
            checkUpdate.Click += (_, _) => _ = model.CheckUpdates();
            installUpdate.Click += (_, _) => _ = model.InstallUpdate();

            var updateBody = new StackPanel { Spacing = Tokens.Number("DvSpace4") };
            updateBody.Children.Add(updateDetail);
            updateBody.Children.Add(updateChecks);
            var updateActions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
            updateActions.Children.Add(checkUpdate);
            updateActions.Children.Add(installUpdate);
            updates.Body = updateBody;
            updates.Actions = updateActions;
            Children.Add(updates);
        }

        updates.Title = model.UpdatesTitle;
        updateDetail!.Text = model.UpdatesDetail;
        refreshingUpdates = true;
        updateChecks!.Value = model.UpdateChecksEnabled;
        refreshingUpdates = false;
        checkUpdate!.IsEnabled = model.CanCheckUpdates;
        installUpdate!.Content = model.InstallLabel;
        installUpdate.IsEnabled = model.CanInstallUpdate;
        installUpdate.Visibility = model.CanInstallUpdate ? Visibility.Visible : Visibility.Collapsed;
        updates.Open = model.UpdatesOpen;
    }

    // Made each time it opens, so a notice from the last save is not shown again.
    private void ShowAbout()
    {
        if (!model.AboutOpen && about is null)
        {
            return;
        }

        if (about is null)
        {
            about = new() { Title = "About DroverHand" };
            about.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) => AboutChanged());
            Children.Add(about);
        }

        if (model.AboutOpen && !about.Open)
        {
            about.Body = new AboutDrover();
        }

        about.Open = model.AboutOpen;

        if (!model.AboutOpen)
        {
            about.Body = null;
        }
    }

    // In the dock the menu's button is one of four equal cells: no surface, no line, the icon over the word.
    private void ShapeForDock()
    {
        var trigger = menu.Trigger;
        (trigger.Fill, trigger.HoverFill, trigger.Line, trigger.Ink, trigger.Radius, trigger.RingInside) =
            (null, null, null, "DvText2", null, true);
        trigger.MinHeight = Tokens.Number("DvTargetTouch") + Tokens.Number("DvSpace3");

        // The cell is the button, as for the links beside it: padding at its sides would cut the word short.
        trigger.Padding = new(0);
        trigger.FontSize = Tokens.Number("DvText12");
        trigger.HorizontalAlignment = HorizontalAlignment.Stretch;

        if (trigger.Content is StackPanel content)
        {
            content.Orientation = Orientation.Vertical;
            content.Spacing = Tokens.Number("DvSpace1");
            foreach (var part in content.Children.OfType<FrameworkElement>())
            {
                part.HorizontalAlignment = HorizontalAlignment.Center;
            }
        }
    }

    private static MenuItem Item(string label, IconName icon, Action choose)
    {
        var item = MenuItem.Marked(icon, label);
        item.Selected += (_, _) => choose();
        return item;
    }

    // The item that opened the dialog is in a closed menu, so the focus goes back to the menu's own button.
    private void NotificationsChanged()
    {
        if (notifications is not null && !notifications.Open && model.NotificationsOpen)
        {
            model.NotificationsOpen = false;
            menu.ReturnFocusToTrigger();
        }
    }

    private void UpdatesChanged()
    {
        if (updates is not null && !updates.Open && model.UpdatesOpen)
        {
            model.UpdatesOpen = false;
            menu.ReturnFocusToTrigger();
        }
    }

    private void AboutChanged()
    {
        if (about is not null && !about.Open && model.AboutOpen)
        {
            model.AboutOpen = false;
            menu.ReturnFocusToTrigger();
        }
    }

    private void UpdateChecksChanged()
    {
        if (!refreshingUpdates && updateChecks is not null)
        {
            model.SetUpdateChecks(updateChecks.Value);
        }
    }

    #endregion
}
