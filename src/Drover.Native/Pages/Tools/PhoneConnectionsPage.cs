namespace Drover.Native.Pages;

/// <summary>
/// Connect phone providers to the space, test and replace their encrypted keys, and see the tools each ready provider
/// adds. Members see read-only status; space owners and admins can change connections.
/// </summary>
public sealed class PhoneConnectionsPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly StackPanel headerContent = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly PhoneConnectionViewModel model = Make<PhoneConnectionViewModel>();

    private readonly Select provider = new() { Label = "Provider" };

    private readonly TextBlock providerHint = Styles.Text(null, "DvTextSecondary");

    private readonly StackPanel connectTools = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly Field keyField;

    private readonly Field newKeyField;

    private readonly Sheet connectSheet;

    private readonly Dialog replaceDialog;

    private readonly Dialog disconnectDialog;

    private readonly TextBlock disconnectBody = Styles.Text(
        "Disconnecting this provider removes its stored key and takes its phone tools away from bots in this space.");

    private readonly StatusNote connectProblem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote replaceProblem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote disconnectProblem = new() { Kind = NoteKind.Danger };

    private readonly TextBlock connectBusy = PageParts.Waiting(string.Empty);

    private readonly TextBlock replaceBusy = PageParts.Waiting(string.Empty);

    private readonly TextBlock disconnectBusy = PageParts.Waiting(string.Empty);

    private readonly Button cancelConnect;

    private readonly Button submitConnect;

    private readonly Button cancelReplace;

    private readonly Button saveKey;

    private readonly Button keepConnection;

    private readonly Button confirmDisconnect;

    private bool refreshingProvider;

    #endregion

    #region Constructors

    public PhoneConnectionsPage()
    {
        keyField = PageParts.Field(
            "API key",
            string.Empty,
            value => model.Key = value,
            "password",
            "Stored encrypted and never shown again.");
        newKeyField = PageParts.Field(
            "New key",
            string.Empty,
            value => model.NewKey = value,
            "password",
            "Stored encrypted and never shown again.");

        provider.RegisterPropertyChangedCallback(Select.ValueProperty, (_, _) =>
        {
            if (!refreshingProvider)
            {
                model.ChooseKind(provider.Value);
                Refresh();
            }
        });

        (connectSheet, cancelConnect, submitConnect) = BuildConnectSheet();
        (replaceDialog, cancelReplace, saveKey) = BuildReplaceDialog();
        (disconnectDialog, keepConnection, confirmDisconnect) = BuildDisconnectDialog();

        layout.Body.Add(headerContent);
        layout.Body.Add(connectSheet);
        layout.Body.Add(replaceDialog);
        layout.Body.Add(disconnectDialog);
        Unloaded += (_, _) => CloseDialogs();
        Content = layout;
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Phone · DroverHand";

    #endregion

    #region Private Methods

    protected override async Task Opened(RouteMatch<Type> route)
    {
        await model.Open();
        Refresh();
    }

    private (Sheet, Button, Button) BuildConnectSheet()
    {
        var cancel = Dismiss("Cancel", model.CloseConnect);
        var submit = PageParts.Action("Connect", ConnectAndTest, Refresh, kind: ButtonKind.Primary);
        var sheet = new Sheet
        {
            Title = "Connect a phone provider",
            InitialFocus = keyField,
            Closing = () => !model.Busy,
            Body = PageParts.SheetBody(provider, providerHint, keyField, connectTools, connectProblem, connectBusy),
            Actions = PageParts.Row(cancel, submit),
        };
        WhenClosed(sheet, model.CloseConnect);
        keyField.Submitted += async (_, _) => await Submit(ConnectAndTest);
        return (sheet, cancel, submit);
    }

    private (Dialog, Button, Button) BuildReplaceDialog()
    {
        var cancel = Dismiss("Cancel", model.CloseReplacement);
        var submit = PageParts.Action("Save key", ReplaceKey, Refresh, kind: ButtonKind.Primary);
        var dialog = new Dialog
        {
            Title = "Replace key",
            InitialFocus = newKeyField,
            Closing = () => !model.Busy,
            Body = PageParts.SheetBody(newKeyField, replaceProblem, replaceBusy),
            Actions = PageParts.Row(cancel, submit),
        };
        WhenClosed(dialog, model.CloseReplacement);
        newKeyField.Submitted += async (_, _) => await Submit(ReplaceKey);
        return (dialog, cancel, submit);
    }

    private (Dialog, Button, Button) BuildDisconnectDialog()
    {
        var keep = Dismiss("Keep connection", model.CloseDisconnect);
        var confirm = PageParts.Action("Disconnect", model.Disconnect, Refresh, kind: ButtonKind.Danger);
        var dialog = new Dialog
        {
            Title = "Disconnect phone provider?",
            InitialFocus = keep,
            Closing = () => !model.Busy,
            Body = PageParts.SheetBody(disconnectBody, disconnectProblem, disconnectBusy),
            Actions = PageParts.Row(keep, confirm),
        };
        WhenClosed(dialog, model.CloseDisconnect);
        return (dialog, keep, confirm);
    }

    private Button Dismiss(string label, Action close) => PageParts.Action(label, () =>
    {
        close();
        return Task.CompletedTask;
    }, Refresh);

    private void WhenClosed(Dialog dialog, Action close) =>
        dialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!dialog.Open)
            {
                close();
                Refresh();
            }
        });

    private async Task Submit(Func<Task> work)
    {
        var pending = work();
        Refresh();
        await pending;
        Refresh();
    }

    private Task ConnectAndTest()
    {
        if (!model.Busy)
        {
            model.Key = keyField.ReadValue();
        }

        return model.ConnectAndTest();
    }

    private Task ReplaceKey()
    {
        if (!model.Busy)
        {
            model.NewKey = newKeyField.ReadValue();
        }

        return model.ReplaceKey();
    }

    private void OpenConnect()
    {
        model.OpenConnect();
        Refresh();
    }

    private void CloseDialogs()
    {
        model.CloseConnect();
        model.CloseReplacement();
        model.CloseDisconnect();
        Refresh();
    }

    private void Refresh()
    {
        headerContent.Children.Clear();

        var header = new ScreenHeader
        {
            Title = "Phone",
            BackLabel = "Back to tool connections",
            BackAddress = Addresses.Tools,
        };
        if (model.CanConnect && model.Connections.Count > 0)
        {
            var add = new IconButton
            {
                Icon = IconName.Plus,
                Label = "Connect a phone provider",
                VerticalAlignment = VerticalAlignment.Center,
            };
            AutomationProperties.SetAutomationId(add, "AddPhoneProvider");
            add.Click += (_, _) => OpenConnect();
            header.Actions.Add(add);
        }

        headerContent.Children.Add(header);
        headerContent.Children.Add(new Link
        {
            Text = "Read the phone setup guide",
            Address = "https://github.com/Forrest-Technologies/droverhand/blob/develop/docs/phone-calls.md",
            OpensBeside = true,
            MinHeight = Targets.Minimum,
        });

        var dialogOpen = model.Editing || model.Replacing is not null || model.Disconnecting is not null;
        if (!dialogOpen && model.TestMessage is { } okMessage)
        {
            headerContent.Children.Add(new StatusNote { Text = okMessage, Kind = NoteKind.Ok });
        }

        if (!dialogOpen && model.Problem is { } actionProblem)
        {
            headerContent.Children.Add(new StatusNote { Text = actionProblem, Kind = NoteKind.Danger });
        }

        if (!dialogOpen && model.BusyWords is { } working)
        {
            headerContent.Children.Add(PageParts.Waiting(working));
        }

        if (model.LoadProblem is { } problem)
        {
            var failed = new EmptyState
            {
                Title = "DroverHand could not load the phone connections",
                Cause = problem,
                ActionLabel = "Try again",
            };
            failed.Action += async (_, _) => { await model.Load(); Refresh(); };
            headerContent.Children.Add(failed);
        }
        else if (model.State is null)
        {
            headerContent.Children.Add(PageParts.Waiting("Loading phone connections."));
        }
        else if (!model.PhoneCallsAllowed)
        {
            headerContent.Children.Add(Styles.Text("Phone calls are turned off on this server.", "DvTextSecondary"));
        }
        else if (model.Connections.Count == 0)
        {
            headerContent.Children.Add(Empty());
        }
        else
        {
            foreach (var connection in model.Connections)
            {
                headerContent.Children.Add(ConnectionCard(connection));
            }

            if (!model.CanEdit)
            {
                headerContent.Children.Add(Styles.Text(
                    "An owner or admin of the space can connect or change phone providers.",
                    "DvTextSecondary"));
            }
        }

        RefreshConnect();
        RefreshDialogs();
    }

    private UIElement Empty()
    {
        if (!model.CanEdit)
        {
            return Styles.Text(
                "This space has no phone provider yet. A space owner or admin can connect one.",
                "DvTextSecondary");
        }

        if (model.AvailableKinds.Count == 0)
        {
            return Styles.Text("No phone providers are available on this server.", "DvTextSecondary");
        }

        var empty = new EmptyState
        {
            Title = "No phone provider yet",
            Cause = "Connect a phone provider so bots can place and check calls. Keys are stored encrypted and never shown again.",
            ActionLabel = "Connect a phone provider",
        };
        empty.Action += (_, _) => OpenConnect();
        return empty;
    }

    private ListCard ConnectionCard(PhoneConnectionResponse connection)
    {
        var (statusWords, statusKind) = connection.Status switch
        {
            "ready" => ("Connected", BadgeKind.Ok),
            "failed" => ("Test failed", BadgeKind.Danger),
            _ => ("Needs a test", BadgeKind.Warn),
        };
        var keyWords = connection.HasKey ? "Key stored" : "No key stored";
        var facts = connection.TestedAt is { } tested
            ? $"{keyWords}. Tested {tested.ToLocalTime():d MMM yyyy, HH:mm}."
            : keyWords;

        var card = new ListCard
        {
            Title = connection.DisplayName,
            Facts = facts,
            Status = new Badge { Text = statusWords, Kind = statusKind },
            Trailing = CardMenu(connection),
        };

        var beneath = PageParts.Column();

        if (connection.Status is "failed" && !string.IsNullOrWhiteSpace(connection.LastError))
        {
            beneath.Children.Add(new StatusNote { Text = connection.LastError, Kind = NoteKind.Danger });
        }

        var tools = model.ToolsFor(connection);
        if (tools.Count > 0)
        {
            beneath.Children.Add(ToolsList("Tools added to this space", tools));
        }
        else if (connection.Status is "pending")
        {
            beneath.Children.Add(Styles.Text(
                "Test this connection to add its tools to this space.",
                "DvTextSecondary"));
        }

        card.Beneath = beneath.Children.Count > 0 ? beneath : null;
        return card;
    }

    private Menu? CardMenu(PhoneConnectionResponse connection)
    {
        if (!model.CanEdit)
        {
            return null;
        }

        var enabled = !model.Busy;
        var menu = new Menu
        {
            Label = "More",
            AccessibleLabel = $"More for {connection.DisplayName}",
            TriggerIcon = IconName.More,
            ShowTriggerLabel = false,
        };
        menu.Items.Add(PageParts.MenuEntry(IconName.Edit, "Replace key", () => _ = Submit(() => model.OpenReplacement(connection)), enabled));
        menu.Items.Add(PageParts.MenuEntry(IconName.Check, "Test connection", () => _ = Submit(() => model.Test(connection.Kind)), enabled));
        menu.Items.Add(PageParts.MenuEntry(IconName.Remove, $"Disconnect {connection.DisplayName}", () => _ = Submit(() => model.OpenDisconnect(connection)), enabled, removes: true));
        return menu;
    }

    private static StackPanel ToolsList(string heading, IReadOnlyList<string> tools)
    {
        var panel = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        panel.Children.Add(Styles.Text(heading, "DvTextLabel"));
        foreach (var tool in tools)
        {
            panel.Children.Add(Styles.Text(tool, "DvTextSecondary"));
        }

        return panel;
    }

    private void RefreshConnect()
    {
        if (!model.Editing)
        {
            SetField(keyField, string.Empty);
            connectTools.Children.Clear();
            return;
        }

        refreshingProvider = true;
        IReadOnlyList<SelectOption> options = [.. model.ConnectChoices.Select(kind => new SelectOption(kind.Kind, kind.DisplayName))];
        if (!provider.Options.SequenceEqual(options))
        {
            provider.Options = options;
        }

        provider.Value = model.Kind;
        provider.Disabled = model.Busy;
        SetText(providerHint, model.KeyHint);
        SetField(keyField, model.Key);

        connectTools.Children.Clear();
        var tools = model.SelectedKindTools;
        if (tools.Count > 0)
        {
            connectTools.Children.Add(ToolsList("Tools this provider adds", tools));
        }

        connectTools.Visibility = Shown(tools.Count > 0);
        connectProblem.Text = model.Problem;
        SetText(connectBusy, model.BusyWords);
        submitConnect.IsEnabled = !model.Busy;
        cancelConnect.IsEnabled = !model.Busy;
        refreshingProvider = false;
    }

    private void RefreshDialogs()
    {
        if (model.Replacing is { } replacing)
        {
            replaceDialog.Title = $"Replace the key for {replacing.DisplayName}";
        }

        SetField(newKeyField, model.NewKey);
        replaceProblem.Text = model.Replacing is not null ? model.Problem : null;
        SetText(replaceBusy, model.Replacing is not null ? model.BusyWords : null);
        saveKey.IsEnabled = !model.Busy;
        cancelReplace.IsEnabled = !model.Busy;

        if (model.Disconnecting is { } disconnecting)
        {
            disconnectDialog.Title = $"Disconnect {disconnecting.DisplayName}?";
        }

        disconnectProblem.Text = model.Disconnecting is not null ? model.Problem : null;
        SetText(disconnectBusy, model.Disconnecting is not null ? model.BusyWords : null);
        confirmDisconnect.IsEnabled = !model.Busy;
        keepConnection.IsEnabled = !model.Busy;

        connectSheet.Open = model.Editing;
        replaceDialog.Open = model.Replacing is not null;
        disconnectDialog.Open = model.Disconnecting is not null;
    }

    private void SetField(Field field, string value)
    {
        field.Disabled = model.Busy;
        if (field.Value != value)
        {
            field.Value = value;
        }
    }

    private static void SetText(TextBlock text, string? words)
    {
        text.Text = words ?? string.Empty;
        text.Visibility = Shown(!string.IsNullOrEmpty(words));
    }

    private static Visibility Shown(bool visible) => visible ? Visibility.Visible : Visibility.Collapsed;

    #endregion
}
