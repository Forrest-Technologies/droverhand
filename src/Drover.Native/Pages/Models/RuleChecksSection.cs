namespace Drover.Native.Pages;

/// <summary>The decision model section under the space's model connections.</summary>
internal sealed class RuleChecksSection : Grid
{
    #region Private Fields

    private readonly RuleChecksViewModel model;

    private readonly TextBlock details = Styles.Text(null, "DvTextSecondary");

    private readonly StackPanel summary = new();

    private readonly TextBlock checkedAt = Styles.Text(null, "DvTextCaption");

    private readonly StatusNote sectionProblem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote testResult = new() { Kind = NoteKind.Ok };

    private readonly TextBlock busy = PageParts.Waiting(string.Empty);

    private readonly Switch fastComputerUse = new() { Label = RuleChecksViewModel.FastComputerUseLabel };

    private readonly TextBlock fastComputerUseAbout = Styles.Text(null, "DvTextSecondary");

    private readonly StatusNote fastComputerUseProblem = new() { Kind = NoteKind.Danger };

    private readonly TextBlock fastComputerUseBusy = PageParts.Waiting(string.Empty);

    private readonly Select provider = new() { Label = "Provider" };

    private readonly Select modelChoice = new() { Label = "Model" };

    private readonly TextBlock disclosure = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock rulesAffected = Styles.Text(null);

    private readonly Field address;

    private readonly Field account;

    private readonly Field key;

    private readonly Field modelName;

    private readonly Field newKey;

    private readonly Sheet configure;

    private readonly Dialog replacement;

    private readonly Dialog disconnect;

    private readonly StatusNote configureProblem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote replaceProblem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote disconnectProblem = new() { Kind = NoteKind.Danger };

    private readonly TextBlock configureBusy = PageParts.Waiting(string.Empty);

    private readonly TextBlock replaceBusy = PageParts.Waiting(string.Empty);

    private readonly TextBlock disconnectBusy = PageParts.Waiting(string.Empty);

    private readonly Button connect;

    private readonly Button edit;

    private readonly Button test;

    private readonly Button replace;

    private readonly Button remove;

    private readonly Button retry;

    private readonly FlowPanel actions;

    private readonly Button testForm;

    private readonly Button saveKey;

    private readonly Button confirmRemove;

    private readonly Button cancelConfigure;

    private readonly Button cancelReplacement;

    private readonly Button keepConnection;

    private bool refreshingConfiguration;

    private bool refreshingFastComputerUse;

    #endregion

    #region Constructors

    public RuleChecksSection(RuleChecksViewModel model)
    {
        this.model = model;

        address = PageParts.Field("Address", string.Empty, value => model.Address = value, "url");
        account = PageParts.Field("Account ID", string.Empty, value => model.Account = value);
        key = PageParts.Field("API key", string.Empty, value => model.Key = value, "password");
        modelName = PageParts.Field("Model", string.Empty, value => model.Model = value);
        modelName.MaxLength = FieldLimits.ModelName;
        newKey = PageParts.Field("New key", string.Empty, value => model.NewKey = value, "password");

        provider.RegisterPropertyChangedCallback(Select.ValueProperty, (_, _) =>
        {
            if (!refreshingConfiguration && provider.Value != model.Provider?.Kind)
            {
                model.ChooseProvider(provider.Value);
                RefreshConfiguration();
            }
        });
        modelChoice.RegisterPropertyChangedCallback(Select.ValueProperty, (_, _) =>
        {
            if (!refreshingConfiguration && model.ModelChoices.Count != 0)
            {
                model.Model = modelChoice.Value;
            }
        });

        (configure, cancelConfigure, testForm) = ConfigurationSheet();
        (replacement, cancelReplacement, saveKey) = ReplacementDialog();
        (disconnect, keepConnection, confirmRemove) = DisconnectDialog();

        retry = PageParts.Action("Try again", model.Load, Refresh);
        connect = PageParts.Action("Connect a decision model", StartConfiguration, Refresh);
        edit = PageParts.Action("Edit connection", StartConfiguration, Refresh);
        test = PageParts.Action("Test", model.Test, Refresh);
        replace = PageParts.Action("Replace key", StartReplacement, Refresh);
        remove = PageParts.Action("Disconnect", model.OpenDisconnect, Refresh, kind: ButtonKind.Danger);
        actions = PageParts.Row(retry, connect, edit, test, replace, remove);
        fastComputerUse.RegisterPropertyChangedCallback(Switch.ValueProperty, async (_, _) =>
        {
            if (!refreshingFastComputerUse && fastComputerUse.Value != model.FastComputerUse)
            {
                var pending = model.SetFastComputerUse(fastComputerUse.Value);
                Refresh();
                await pending;
                Refresh();
            }
        });
        Children.Add(PageParts.Column(
            PageParts.Card(
                PageParts.CardTitle("Computer use"), fastComputerUse, fastComputerUseAbout,
                fastComputerUseProblem, fastComputerUseBusy),
            PageParts.Card(
                PageParts.CardTitle("Decision model"), details, summary, checkedAt, sectionProblem, testResult, busy,
                actions)));
        Children.Add(configure);
        Children.Add(replacement);
        Children.Add(disconnect);
        Unloaded += (_, _) => CloseDialogs();
        Refresh();
    }

    #endregion

    #region Public Methods

    public async Task Load()
    {
        var pending = model.Load();
        Refresh();
        await pending;
        Refresh();
    }

    #endregion

    #region Private Methods

    private (Sheet, Button, Button) ConfigurationSheet()
    {
        var cancel = Dismiss("Cancel", model.CloseConfiguration);
        var submit = PageParts.Action("Test", ConnectAndTest, Refresh);
        var sheet = new Sheet
        {
            Title = "Connect a decision model",
            InitialFocus = provider,
            Closing = () => !model.Busy,
            Body = PageParts.SheetBody(provider, address, account, key, modelName, modelChoice, disclosure, configureProblem, configureBusy),
            Actions = PageParts.Row(cancel, submit),
        };
        WhenClosed(sheet, model.CloseConfiguration);
        address.Submitted += async (_, _) => await Submit(ConnectAndTest);
        account.Submitted += async (_, _) => await Submit(ConnectAndTest);
        key.Submitted += async (_, _) => await Submit(ConnectAndTest);
        modelName.Submitted += async (_, _) => await Submit(ConnectAndTest);
        return (sheet, cancel, submit);
    }

    private (Dialog, Button, Button) ReplacementDialog()
    {
        var cancel = Dismiss("Cancel", model.CloseReplacement);
        var submit = PageParts.Action("Save key", ReplaceKey, Refresh);
        var dialog = new Dialog
        {
            Title = "Replace key",
            InitialFocus = newKey,
            Closing = () => !model.Busy,
            Body = PageParts.SheetBody(newKey, replaceProblem, replaceBusy),
            Actions = PageParts.Row(cancel, submit),
        };
        WhenClosed(dialog, model.CloseReplacement);
        newKey.Submitted += async (_, _) => await Submit(ReplaceKey);
        return (dialog, cancel, submit);
    }

    private (Dialog, Button, Button) DisconnectDialog()
    {
        var keep = Dismiss("Keep connection", model.CloseDisconnect);
        var confirm = PageParts.Action("Disconnect", model.Disconnect, Refresh, kind: ButtonKind.Danger);
        var dialog = new Dialog
        {
            Title = "Disconnect the decision model?",
            InitialFocus = keep,
            Closing = () => !model.Busy,
            Body = PageParts.SheetBody(rulesAffected, disconnectProblem, disconnectBusy),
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

    private async Task Submit(Func<Task> submit)
    {
        var pending = submit();
        Refresh();
        await pending;
        Refresh();
    }

    private Task ConnectAndTest()
    {
        if (!model.Busy)
        {
            model.Address = address.ReadValue();
            model.Account = account.ReadValue();
            model.Key = key.ReadValue();
            model.Model = model.ModelChoices.Count == 0 ? modelName.ReadValue() : modelChoice.Value;
        }

        return model.ConnectAndTest();
    }

    private Task ReplaceKey()
    {
        if (!model.Busy)
        {
            model.NewKey = newKey.ReadValue();
        }

        return model.ReplaceKey();
    }

    private Task StartConfiguration()
    {
        model.OpenConfiguration();
        return Task.CompletedTask;
    }

    private Task StartReplacement()
    {
        model.OpenReplacement();
        return Task.CompletedTask;
    }

    private void CloseDialogs()
    {
        model.CloseConfiguration();
        model.CloseReplacement();
        model.CloseDisconnect();
        Refresh();
    }

    private void Refresh()
    {
        refreshingFastComputerUse = true;
        fastComputerUse.Value = model.FastComputerUse;
        fastComputerUse.IsEnabled = model.CanChangeFastComputerUse && !model.Busy;
        SetText(fastComputerUseAbout, FastComputerUseWords());
        fastComputerUseProblem.Text = model.FastComputerUseProblem;
        var savingFastComputerUse = model.BusyWords?.Contains("fast computer use", StringComparison.Ordinal) == true;
        SetText(fastComputerUseBusy, savingFastComputerUse ? model.BusyWords : null);
        refreshingFastComputerUse = false;

        var connection = model.State is { JudgedRulesAllowed: true } or { FastComputerUseAllowed: true }
            ? model.Connection
            : null;
        var dialogOpen = model.Editing || model.Replacing || model.ConfirmingDisconnect;
        SetText(details, StateWords());
        summary.Children.Clear();
        if (connection is not null)
        {
            ShowConnection(connection);
        }

        summary.Shown(connection is not null);
        SetText(checkedAt, connection?.TestedAt is { } date ? $"Last tested {date.ToLocalTime():d MMM yyyy, HH:mm}" : null);
        sectionProblem.Text = model.LoadProblem ?? (dialogOpen ? null : model.Problem ?? connection?.LastError);
        testResult.Text = dialogOpen ? null : model.TestMessage;
        SetText(busy, model.State is null && model.LoadProblem is null
            ? "Loading rule checks."
            : dialogOpen || savingFastComputerUse ? null : model.BusyWords);

        ShowAction(retry, model.LoadProblem is not null);
        ShowAction(connect, model.CanConfigure && connection is null);
        ShowAction(edit, model.CanConfigure && connection is not null);
        ShowAction(test, model.CanTest);
        ShowAction(replace, model.CanReplaceKey);
        ShowAction(remove, model.CanEdit && connection is not null);
        var hasActions = actions.Children.Any(child => child.Visibility is Visibility.Visible);
        actions.Visibility = Shown(hasActions);

        RefreshConfiguration();
        RefreshDialogs();
    }


    private string FastComputerUseWords() => model.State switch
    {
        null => "Loading computer use settings.",
        _ when !model.CanManage => RuleChecksViewModel.FastComputerUseMember,
        { FastComputerUseAllowed: false } => RuleChecksViewModel.FastComputerUseServerOff,
        { Connection.Status: "ready" } => RuleChecksViewModel.FastComputerUseAbout,
        { FastComputerUse: true } =>
            $"{RuleChecksViewModel.FastComputerUseAbout} The decision model must be ready before bots can use it.",
        _ => RuleChecksViewModel.FastComputerUseNeedsModel,
    };

    private string? StateWords() => model.State switch
    {
        null when model.LoadProblem is not null => "DroverHand could not load rule checks.",
        null => null,
        { JudgedRulesAllowed: false, FastComputerUseAllowed: true, Connection: null } =>
            "Rule checks are turned off on this server. Connect a decision model here to use fast computer use.",
        { JudgedRulesAllowed: false } => "Rule checks are turned off on this server.",
        { Connection: not null } => null,
        { Kinds.Count: 0 } => "This server offers no decision model.",
        _ when model.CanEdit => "Rules written as a sentence are checked by a decision model. Connect one to use them.",
        _ => "An owner or admin can connect a decision model to check rules written as a sentence.",
    };

    private void ShowConnection(DecisionModelResponse connection)
    {
        var (status, kind) = connection.Status switch
        {
            "ready" => ("Connected", BadgeKind.Ok),
            "failed" => ("Test failed", BadgeKind.Danger),
            "disabled" => ("Off", BadgeKind.Neutral),
            _ => ("Needs a test", BadgeKind.Warn),
        };
        var title = new FlexPanel
        {
            Gap = Tokens.Number("DvSpace2"),
            RowGap = Tokens.Number("DvSpace1"),
            Justify = FlexJustify.SpaceBetween,
        };
        title.Children.Add(Styles.Text(connection.DisplayName, "DvTextLabel").Inked("DvText"));
        title.Children.Add(new Badge { Text = status, Kind = kind, Wraps = true });
        summary.Children.Add(title);
        summary.Children.Add(BotParts.Mono(connection.Model));
        summary.Children.Add(Styles.Text(connection.HasKey ? "Key stored" : "No key stored", "DvTextCaption"));
    }

    private void RefreshConfiguration()
    {
        if (!model.Editing)
        {
            SetField(key, string.Empty);
            return;
        }

        refreshingConfiguration = true;
        IReadOnlyList<SelectOption> options = [.. (model.State?.Kinds ?? [])
            .Select(kind => new SelectOption(kind.Kind, kind.DisplayName))];
        if (!provider.Options.SequenceEqual(options))
        {
            provider.Options = options;
        }

        provider.Value = model.Provider?.Kind ?? string.Empty;
        provider.Disabled = model.Busy;
        address.Label = model.AddressLabel;
        SetField(address, model.Address, model.ShowsAddress);
        SetField(account, model.Account, model.ShowsAccount);
        key.Label = model.KeyLabel ?? string.Empty;
        SetField(key, model.Key, model.KeyLabel is not null);
        SetField(modelName, model.Model, model.ModelChoices.Count == 0);
        RefreshModelChoices();
        SetText(disclosure, model.Disclosure);
        configureProblem.Text = model.Problem;
        SetText(configureBusy, model.BusyWords);
        testForm.IsEnabled = !model.Busy;
        cancelConfigure.IsEnabled = !model.Busy;
        refreshingConfiguration = false;
    }

    private void RefreshModelChoices()
    {
        modelChoice.Visibility = Shown(model.ModelChoices.Count != 0);
        if (model.ModelChoices.Count == 0)
        {
            return;
        }

        var names = model.ModelChoices.Contains(model.Model, StringComparer.Ordinal)
            ? model.ModelChoices : [.. model.ModelChoices, model.Model];
        IReadOnlyList<SelectOption> options = [.. names.Select(name => new SelectOption(name, name))];
        if (!modelChoice.Options.SequenceEqual(options))
        {
            modelChoice.Options = options;
        }

        modelChoice.Value = model.Model;
        modelChoice.Disabled = model.Busy;
    }

    private void RefreshDialogs()
    {
        SetField(newKey, model.NewKey);
        replaceProblem.Text = model.Replacing ? model.Problem : null;
        SetText(replaceBusy, model.Replacing ? model.BusyWords : null);
        saveKey.IsEnabled = !model.Busy;
        cancelReplacement.IsEnabled = !model.Busy;

        rulesAffected.Text = model.DisconnectWords;
        disconnectProblem.Text = model.ConfirmingDisconnect ? model.Problem : null;
        SetText(disconnectBusy, model.ConfirmingDisconnect ? model.BusyWords : null);
        confirmRemove.IsEnabled = !model.Busy;
        keepConnection.IsEnabled = !model.Busy;

        var focusTest = configure.Open && !model.Editing && model.CanTest && !model.CanConfigure;
        var focusConnect = disconnect.Open && !model.ConfirmingDisconnect && model.Connection is null;
        configure.Open = model.Editing;
        replacement.Open = model.Replacing;
        disconnect.Open = model.ConfirmingDisconnect;
        if (focusTest)
        {
            test.Focus(configure.ClosedWith);
        }

        if (focusConnect)
        {
            connect.Focus(disconnect.ClosedWith);
        }
    }

    private void ShowAction(Button button, bool visible)
    {
        button.Visibility = Shown(visible);
        button.IsEnabled = !model.Busy;
    }

    private void SetField(Field field, string value, bool visible = true)
    {
        field.Visibility = Shown(visible);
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
