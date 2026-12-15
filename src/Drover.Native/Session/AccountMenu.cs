namespace Drover.Native.Session;

/// <summary>
/// The account menu: the way to the appearance choices, the ways to the settings screens, what the app is, and
/// signing out. In the bar it carries the person's name; compact, in a phone's dock, it is an icon over the word
/// "Settings". The same groups fit a phone sheet and the desktop side panel.
/// </summary>
public sealed class AccountMenu : Grid
{
    #region Private Fields

    private readonly AccountMenuViewModel model = ActivatorUtilities.CreateInstance<AccountMenuViewModel>(((App)Application.Current).Services);

    private readonly PlainButton trigger = new() { Fill = "DvBg2", Line = "DvLine" };

    private readonly Icon gear = new() { NameOfIcon = IconName.Settings, Size = 20, VerticalAlignment = VerticalAlignment.Center };

    private readonly TextBlock name = new() { TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center };

    private Sheet? settings;

    private Field? search;

    private StackPanel? destinations;

    // Dialogs are constructed lazily on first open so every page bar and phone dock avoids building unused overlays.
    private Dialog? notifications;

    private Dialog? updates;

    private TextBlock? updateDetail;

    private Switch? updateChecks;

    private Button? checkUpdate;

    private Button? installUpdate;

    private bool refreshingUpdates;

    private Dialog? about;

    #endregion

    #region Constructors

    public AccountMenu()
    {
        var content = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        content.Children.Add(gear);
        content.Children.Add(name);
        trigger.Content = content;
        trigger.Click += (_, _) => OpenSettings();
        AutomationProperties.SetAutomationId(trigger, "OpenSettings");
        Children.Add(trigger);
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

    internal void FitLabel(double width)
    {
        name.MaxWidth = Math.Max(0, width - trigger.Padding.Left - trigger.Padding.Right
            - gear.Size - Tokens.Number("DvSpace2") - 2 * Tokens.Number("DvBorder"));
    }

    /// <summary>
    /// Puts the focus on the menu's button, when the menu is showing: where it belongs after the appearance choices,
    /// which the shell shows over the screen, have closed. The ring shows only when the keyboard closed them.
    /// </summary>
    public bool FocusTrigger(FocusState closedWith) => trigger.Focus(closedWith);

    #endregion

    #region Private Methods

    private void Show()
    {
        name.Text = model.Label;
        AutomationProperties.SetName(trigger, model.AccessibleLabel ?? model.Label);
        gear.Foreground = trigger.CurrentInk;
        if (Compact)
        {
            ShapeForDock();
        }
        else
        {
            trigger.HorizontalAlignment = HorizontalAlignment.Left;
            trigger.Padding = Tokens.Space("DvSpace3", "DvSpace1");
        }

        ShowNotifications();
        ShowUpdates();
        ShowAbout();
        if (settings?.Open is true)
        {
            ShowDestinations();
        }
    }

    private void OpenSettings()
    {
        if (settings is null)
        {
            search = new Field { Label = "Find a setting" };
            AutomationProperties.SetAutomationId(search, "SettingsSearch");
            destinations = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
            search.RegisterPropertyChangedCallback(Field.ValueProperty, (_, _) => ShowDestinations());
            destinations.KeyDown += Move;
            settings = new Sheet { Title = "Settings", Body = PageParts.Column(search, destinations) };
            Children.Add(settings);
        }

        search!.Value = string.Empty;
        ShowDestinations();
        settings.Open = true;
    }

    private void ShowDestinations()
    {
        if (destinations is null || search is null)
        {
            return;
        }

        destinations.Children.Clear();
        var query = search.Value.Trim();
        Group("Preferences",
            ("Appearance", IconName.Settings, model.OpenAppearance),
            ("Notifications", IconName.Speaker, model.OpenNotifications),
            (VoiceWords.PageTitle, IconName.Microphone, () => model.Open(Addresses.Voice)));
        Group("Bots and automation",
            ("Models", IconName.Model, () => model.Open(Addresses.Models)),
            (BotDefaultsViewModel.ScreenTitle, IconName.Crew, () => model.Open(Addresses.BotDefaults)),
            (InstructionsViewModel.ScreenTitle, IconName.File, () => model.Open(Addresses.Instructions)),
            (RulesViewModel.ScreenTitle, IconName.StateDone, () => model.Open(Addresses.Rules)),
            (RoutinesPageViewModel.Heading, IconName.Regenerate, () => model.Open(Addresses.Routines)),
            (ApprovalsViewModel.ScreenTitle, IconName.Check, () => model.Open(Addresses.Approvals)));
        Group("Connections",
            (ComputersViewModel.ScreenTitle, IconName.Screen, () => model.Open(Addresses.Computers)),
            ("Extensions", IconName.Box, () => model.Open(Addresses.Extensions)),
            model.ShowsGit ? (GitViewModel.ScreenTitle, IconName.Command, () => model.Open(Addresses.Git)) : null);
        Group("System",
            ("Usage", IconName.StateDoing, () => model.Open(Addresses.Usage)),
            model.ShowsStatus ? ("Status", IconName.Radio, () => model.Open(Addresses.Status)) : null,
            model.ShowsUpdates ? (model.UpdatesLabel, IconName.Download, model.OpenUpdates) : null,
            ("About DroverHand", IconName.Info, model.OpenAbout));
        Group(model.PersonName ?? "Account", ("Sign out", IconName.ExternalLink, () => _ = model.SignOut()));

        if (destinations.Children.Count == 0)
        {
            destinations.Children.Add(Styles.Text("No matching settings.", "DvTextSecondary"));
        }

        void Group(string title, params (string Label, IconName Icon, Action Choose)?[] entries)
        {
            var group = new StackPanel();
            foreach (var entry in entries)
            {
                if (entry is not { } item || (!title.Contains(query, StringComparison.CurrentCultureIgnoreCase)
                    && !item.Label.Contains(query, StringComparison.CurrentCultureIgnoreCase)))
                {
                    continue;
                }

                var row = MenuItem.Marked(item.Icon, item.Label);
                row.Click += (_, _) =>
                {
                    settings!.Open = false;
                    DispatcherQueue.TryEnqueue(() => item.Choose());
                };
                group.Children.Add(row);
            }

            if (group.Children.Count > 0)
            {
                var heading = PageParts.CardTitle(title);
                heading.Margin = Tokens.Space("DvSpace3", "DvSpace1");
                group.Children.Insert(0, heading);
                destinations.Children.Add(group);
            }
        }
    }

    private void Move(object sender, KeyRoutedEventArgs args)
    {
        if (args.Key is not (VirtualKey.Up or VirtualKey.Down or VirtualKey.Home or VirtualKey.End))
        {
            return;
        }

        var rows = destinations!.Children.OfType<StackPanel>().SelectMany(group => group.Children.OfType<MenuItem>()).ToList();
        var current = rows.FindIndex(row => row.FocusState is not FocusState.Unfocused);
        if (current < 0)
        {
            return;
        }

        var next = args.Key switch
        {
            VirtualKey.Up => (current + rows.Count - 1) % rows.Count,
            VirtualKey.Down => (current + 1) % rows.Count,
            VirtualKey.Home => 0,
            _ => rows.Count - 1,
        };
        rows[next].TakeFocus();
        args.Handled = true;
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

            var updateBody = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
            updateBody.Children.Add(updateDetail);
            updateBody.Children.Add(updateChecks);
            updates.Body = updateBody;
            updates.Actions = PageParts.Row(checkUpdate, installUpdate);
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

    // In the dock the menu's button is one of five equal cells, with the icon over the word.
    private void ShapeForDock()
    {
        (trigger.Fill, trigger.HoverFill, trigger.Line, trigger.Ink, trigger.Radius, trigger.RingInside) =
            (null, "DvBg3", null, "DvText2", null, true);
        trigger.MinHeight = PhoneNav.CellHeight;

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
                if (part is TextBlock label)
                {
                    label.TextTrimming = TextTrimming.CharacterEllipsis;
                }
            }
        }
    }

    // The item that opened the dialog is in a closed menu, so the focus goes back to the menu's own button.
    private void NotificationsChanged()
    {
        if (notifications is not null && !notifications.Open && model.NotificationsOpen)
        {
            model.NotificationsOpen = false;
            trigger.TakeFocus();
        }
    }

    private void UpdatesChanged()
    {
        if (updates is not null && !updates.Open && model.UpdatesOpen)
        {
            model.UpdatesOpen = false;
            trigger.TakeFocus();
        }
    }

    private void AboutChanged()
    {
        if (about is not null && !about.Open && model.AboutOpen)
        {
            model.AboutOpen = false;
            trigger.TakeFocus();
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
