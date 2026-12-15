namespace Drover.Native.Pages;

/// <summary>Inspect, add, and test connections and replace their encrypted keys.</summary>
public sealed class ModelConnectionsPage : Screen
{
    #region Private Fields

    private static readonly ILogger logger = Log.For<ModelConnectionsPage>();

    private readonly WorkLayout layout = new();

    private readonly StackPanel headerContent = new() { Spacing = Tokens.Number("DvSpace2") };

    private Dictionary<Guid, ListCard> cards = [];

    private ModelCatalogList? catalogList;

    private readonly ModelConnectionsViewModel model = Make<ModelConnectionsViewModel>();

    private readonly RuleChecksSection ruleChecks = new(Make<RuleChecksViewModel>());

    private readonly Sheet addSheet = new() { Title = "Add a model connection" };

    private readonly Dialog removeDialog;

    private readonly ContentControl removalWarning = new() { HorizontalContentAlignment = HorizontalAlignment.Stretch };

    private readonly TextBlock removeBody = Styles.Text(string.Empty);

    private readonly StatusNote removeProblem = new() { Kind = NoteKind.Danger };

    private readonly Button confirmRemove;

    private Drover.Contracts.Models.ModelConnectionSummary? removing;

    private readonly Dialog replaceDialog = new();

    private readonly Select provider = new() { Label = "Provider" };

    private readonly SegmentedControl providerSegments = new() { Label = "Provider", Fills = true };

    private readonly TextBlock onlyKind = Styles.Text(string.Empty, "DvTextSecondary");

    private readonly TextBlock providersLoading = PageParts.Waiting(NamedProviders.LoadingWords);

    private readonly EmptyState providersFailed = new() { Title = NamedProviders.FailedTitle, Cause = NamedProviders.FailedCause, ActionLabel = NamedProviders.RetryWords };

    private readonly TextBlock reach = Styles.Text(NamedProviders.ReachWords, "DvTextSecondary");

    private readonly Link keyLink = new();

    private readonly TextBlock planLine = Styles.Text(string.Empty, "DvTextSecondary");

    /// <summary>The sign-in's state in "Add a connection": its sentence, a code or a pasted one, and its actions.</summary>
    private readonly ModelSignInPanel signInState;

    /// <summary>The sign-in's state on the card it was started from, while it is drawn there.</summary>
    private ModelSignInPanel? cardSignIn;

    private readonly Field nameField;

    private readonly Field baseUrlField;

    private readonly Field keyField;

    private readonly Field newKeyField;

    private readonly StatusNote addProblem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote addBusy = new() { Kind = NoteKind.Info };

    private readonly StatusNote replaceProblem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote replaceBusy = new() { Kind = NoteKind.Info };

    private readonly Sheet settingsSheet = new();

    private readonly Dialog clearDialog;

    private readonly TextBlock modelId = BotParts.Mono();

    private readonly TextBlock settingsIntro = Styles.Text(string.Empty, "DvTextSecondary");

    private readonly TextBlock clearBody = Styles.Text(string.Empty);

    private readonly TextBlock effortsLabel = Styles.Text("Effort levels", "DvTextLabel");

    private readonly TextBlock priceHeading = Styles.Text("Price per million tokens", "DvTextLabel");

    private readonly Switch toolsSwitch = new() { Label = "Calls tools" };

    private readonly Switch visionSwitch = new() { Label = "Reads images" };

    private readonly Switch reasoningSwitch = new() { Label = "Thinks before answering" };

    private readonly Switch structuredSwitch = new() { Label = "Answers in a set shape" };

    private readonly Switch imageSwitch = new() { Label = "Makes images" };

    private readonly Dictionary<string, Switch> effortSwitches = ModelSettingsForm.EffortLevels.ToDictionary(level => level, level => new Switch { Label = level });

    private readonly FlexPanel efforts;

    private readonly Field contextField;

    private readonly Field outputField;

    private readonly Field inputPriceField;

    private readonly Field outputPriceField;

    private readonly Field cachedPriceField;

    private readonly Field currencyField;

    private readonly StatusNote settingsProblem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote settingsBusy = new() { Kind = NoteKind.Info };

    private readonly Button useProvidersValues;

    private readonly Button saveSettings;

    private readonly Button keepThem;

    private readonly Button removeSettings;

    private readonly Button changeAddress;

    private readonly Field blankField;

    private readonly Button cancelAdd;

    private readonly Button addButton;

    private readonly Button cancelReplace;

    private readonly Button saveKey;

    #endregion

    #region Constructors

    public ModelConnectionsPage()
    {
        nameField = PageParts.Field("Connection name", string.Empty, value => model.Name = value);
        AutomationProperties.SetAutomationId(nameField, "ModelConnectionName");
        baseUrlField = PageParts.Field("Base address", string.Empty, value => model.BaseUrl = value, "url");
        blankField = PageParts.Field(string.Empty, string.Empty, value =>
        {
            if (value != model.Named.BlankValue)
            {
                model.Named.SetBlank(value);
            }
        });
        keyField = PageParts.Field("Key", string.Empty, value => model.ApiKey = value, "password", model.Named.KeyHint);
        newKeyField = PageParts.Field("New key", string.Empty, value => model.NewKey = value, "password",
            "Stored encrypted and never shown again.");
        provider.RegisterPropertyChangedCallback(Select.ValueProperty, (_, _) => ChooseProvider(provider.Value));
        providerSegments.RegisterPropertyChangedCallback(SegmentedControl.ValueProperty, (_, _) => ChooseProvider(providerSegments.Value));
        providersFailed.Action += async (_, _) => { await model.RetryProviders(); UpdateAddForm(); };
        changeAddress = PageParts.Action(NamedProviders.ChangeAddressWords, () => { model.ChangeAddress(); UpdateAddForm(); return Task.CompletedTask; }, UpdateAddForm);
        nameField.SizeChanged += (_, _) => UpdateAddForm();
        nameField.Submitted += (_, _) => Run(model.Add);
        baseUrlField.Submitted += (_, _) => Run(model.Add);
        blankField.Submitted += (_, _) => Run(model.Add);
        keyField.Submitted += (_, _) => Run(model.Add);
        newKeyField.Submitted += (_, _) => Run(ReplaceKey);

        cancelAdd = PageParts.Action("Cancel", CancelAdd, Refresh);
        addButton = PageParts.Action("Add connection", model.Add, Refresh, kind: ButtonKind.Primary);
        signInState = SignInPanel(stretch: true);

        // A sign-in by code changes state while it waits (the code, then done or ran out): both drawings follow it at
        // once, without rebuilding the cards, so a code being pasted keeps its field and its focus.
        model.SignIn.PropertyChanged += (_, _) =>
        {
            UpdateSignInForm();
            cardSignIn?.Refresh(shown: true, takeFocus: true);
        };
        addSheet.Body = PageParts.SheetBody(onlyKind, providerSegments, provider, providersLoading, providersFailed, nameField, reach, blankField, baseUrlField, changeAddress, keyField, keyLink, planLine, signInState, addProblem, addBusy);
        addSheet.Actions = PageParts.Row(cancelAdd, addButton);
        nameField.Loaded += (_, _) => { if (addSheet.Open) { nameField.TakeFocus(); } };
        addSheet.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (addSheet.Open)
            {
                addSheet.DispatcherQueue.TryEnqueue(() => nameField.TakeFocus());
            }
            else
            {
                CloseAdd();
            }
        });

        cancelReplace = PageParts.Action("Cancel", CancelReplace, Refresh);
        saveKey = PageParts.Action("Save key", ReplaceKey, Refresh, kind: ButtonKind.Primary);
        var cancelRemove = PageParts.Action("Cancel", CancelRemoval, Refresh);
        confirmRemove = PageParts.Action("Remove", RemoveConnection, Refresh);
        confirmRemove.Kind = ButtonKind.Danger;
        // A key released after opening the dialog would otherwise activate Cancel.
        removalWarning.Content = removeBody;
        removalWarning.LostFocus += (_, _) => removalWarning.IsTabStop = false;
        removeDialog = new Dialog { InitialFocus = removalWarning };
        removeDialog.Body = PageParts.SheetBody(removalWarning, removeProblem);
        removeDialog.Actions = PageParts.Row(cancelRemove, confirmRemove);

        replaceDialog.Body = PageParts.SheetBody(newKeyField, replaceProblem, replaceBusy);
        replaceDialog.Actions = PageParts.Row(cancelReplace, saveKey);
        newKeyField.Loaded += (_, _) => { if (replaceDialog.Open) { newKeyField.TakeFocus(); } };
        replaceDialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (replaceDialog.Open)
            {
                replaceDialog.DispatcherQueue.TryEnqueue(() => newKeyField.TakeFocus());
            }
            else
            {
                CloseReplace();
            }
        });

        contextField = PageParts.Field("Context size (tokens)", string.Empty, value => model.Settings.ContextSize = value, "number");
        outputField = PageParts.Field("Longest answer (tokens)", string.Empty, value => model.Settings.MaxOutputSize = value, "number");
        inputPriceField = PageParts.Field("Input", string.Empty, value => model.Settings.InputPrice = value, "number");
        outputPriceField = PageParts.Field("Output", string.Empty, value => model.Settings.OutputPrice = value, "number");
        cachedPriceField = PageParts.Field("Cached", string.Empty, value => model.Settings.CachedPrice = value, "number");
        currencyField = PageParts.Field("Currency", string.Empty, value => model.Settings.Currency = value);
        currencyField.MaxLength = FieldLimits.CurrencyCode;
        BindSwitch(toolsSwitch, on => model.Settings.ToolCalling = on);
        BindSwitch(visionSwitch, on => model.Settings.Vision = on);
        BindSwitch(reasoningSwitch, on => { model.Settings.Reasoning = on; UpdateSettingsForm(); });
        BindSwitch(structuredSwitch, on => model.Settings.StructuredOutput = on);
        BindSwitch(imageSwitch, on => model.Settings.ImageGeneration = on);

        foreach (var (level, toggle) in effortSwitches)
        {
            BindSwitch(toggle, on => _ = on ? model.Settings.Efforts.Add(level) : model.Settings.Efforts.Remove(level));
        }

        efforts = SettingsRow([.. effortSwitches.Values]);
        var limits = SettingsRow(contextField, outputField);
        var prices = SettingsRow(inputPriceField, outputPriceField, cachedPriceField, currencyField);
        useProvidersValues = PageParts.Action("Use the provider's values", () => { model.AskUseProvidersValues(); return Task.CompletedTask; }, Refresh);
        saveSettings = PageParts.Action("Save", model.SaveSettings, Refresh, kind: ButtonKind.Primary);
        settingsSheet.Body = PageParts.SheetBody(
            BotParts.Column("DvSpace1", modelId, settingsIntro), limits,
            BotParts.Column("DvSpace1", toolsSwitch, visionSwitch, reasoningSwitch, effortsLabel, efforts, structuredSwitch, imageSwitch),
            priceHeading, prices, settingsProblem, settingsBusy);
        settingsSheet.Actions = PageParts.Row(useProvidersValues, saveSettings);
        settingsSheet.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!settingsSheet.Open && model.EditingSettings)
            {
                // Leave the list intact so closing the sheet can restore focus to this model's edit button.
                model.CancelSettings();
                UpdateSettingsForm();
            }
        });

        keepThem = PageParts.Action(ModelSettingsForm.KeepThem, () => { model.KeepSettings(); return Task.CompletedTask; }, Refresh);
        removeSettings = PageParts.Action("Remove", model.UseProvidersValues, Refresh);
        removeSettings.Kind = ButtonKind.Danger;
        clearDialog = new Dialog { Title = ModelSettingsForm.UseProviderTitle, InitialFocus = keepThem };
        clearDialog.Body = PageParts.SheetBody(clearBody);
        clearDialog.Actions = PageParts.Row(keepThem, removeSettings);
        clearDialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!clearDialog.Open && model.ConfirmingClear)
            {
                model.KeepSettings();
                Refresh();
            }
        });

        layout.Body.Add(headerContent);
        layout.Body.Add(ruleChecks);
        layout.Body.Add(addSheet);
        layout.Body.Add(removeDialog);
        layout.Body.Add(replaceDialog);
        layout.Body.Add(settingsSheet);
        layout.Body.Add(clearDialog);
        Unloaded += (_, _) => CloseAll();
        Content = layout;
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Model connections · DroverHand";

    #endregion

    #region Private Methods

    protected override async Task Opened(RouteMatch<Type> route)
    {
        await model.Open();
        Refresh();
        if (route.QueryValue("add") is { } chosen && model.CanEdit
            && model.Named.Options.Any(option => option.Value == chosen))
        {
            model.ChooseProvider(chosen);
            OpenAddSheet();
        }
        await ruleChecks.Load();
    }

    private void Refresh()
    {
        // Keep the search and page when the editor closes, but never carry them to another connection.
        if (catalogList?.Parent is Panel old)
        {
            old.Children.Remove(catalogList);
        }

        if (model.Catalog is null)
        {
            catalogList = null;
        }

        // Keep keyboard focus on the action that started the refresh, through loading and the result.
        var previous = cards;
        var providerWithFocus = previous.Values.FirstOrDefault(card => card.DisclosureHasFocus);
        var focused = previous.Values.Select(card => card.Trailing).OfType<Menu>()
            .FirstOrDefault(menu => menu.Trigger.FocusState is FocusState.Keyboard);
        cards = [];
        headerContent.Children.Clear();
        cardSignIn = null;

        var header = new ScreenHeader { Title = "Model connections" };
        if (model.CanEdit && model.Connections is { Count: > 0 })
        {
            var add = new IconButton
            {
                Icon = IconName.Plus,
                Label = "Add a model connection",
                VerticalAlignment = VerticalAlignment.Center,
            };
            AutomationProperties.SetAutomationId(add, "AddModelConnection");
            add.Click += (_, _) => OpenAddSheet();
            header.Actions.Add(add);
        }

        headerContent.Children.Add(header);
        headerContent.Children.Add(new StatusNote
        {
            Text = model.Notice,
            Kind = model.NoticeIsProblem ? NoteKind.Danger : NoteKind.Ok,
        });

        if (model.LoadProblem is { } problem)
        {
            var failed = new EmptyState
            {
                Title = "DroverHand could not load the model connections",
                Cause = problem,
                ActionLabel = "Try again",
            };
            failed.Action += async (_, _) => { await model.Load(); Refresh(); };
            headerContent.Children.Add(failed);
        }
        else if (model.Connections is null)
        {
            headerContent.Children.Add(PageParts.Waiting("Loading the model connections."));
        }
        else if (model.Connections.Count == 0)
        {
            headerContent.Children.Add(Empty());
        }
        else
        {
            foreach (var connection in model.Connections)
            {
                var card = Connection(connection, previous.GetValueOrDefault(connection.Id) ?? new());
                cards[connection.Id] = card;
                headerContent.Children.Add(card);
            }
        }

        if (providerWithFocus is not null)
        {
            DispatcherQueue.TryEnqueue(() =>
            {
                if (providerWithFocus.IsLoaded)
                {
                    providerWithFocus.FocusDisclosure();
                }
            });
        }
        else if (focused is not null)
        {
            DispatcherQueue.TryEnqueue(() =>
            {
                if (focused.IsLoaded && !focused.IsOpen)
                {
                    focused.ReturnFocusToTrigger();
                }
            });
        }

        UpdateAddForm();
        UpdateReplaceForm();
        UpdateSettingsForm();
        addSheet.Open = model.Adding;
        confirmRemove.IsEnabled = !model.ChangePending;
        replaceDialog.Open = model.Replacing is not null;
        settingsSheet.Open = model.EditingSettings;
        clearDialog.Open = model.ConfirmingClear;
    }

    // A sheet is narrower than a pair of full form columns. Short values can still share a row.
    private static FlexPanel SettingsRow(params UIElement[] controls)
    {
        var row = new FlexPanel { Gap = Tokens.Number("DvSpace2"), CenterItems = false };
        foreach (var control in controls)
        {
            FlexPanel.SetBasis(control, Tokens.Number("DvSpace7") * 3);
            FlexPanel.SetGrow(control, 1);
            row.Children.Add(control);
        }

        return row;
    }

    private static void BindSwitch(Switch toggle, Action<bool> changed) =>
        toggle.RegisterPropertyChangedCallback(Switch.ValueProperty, (_, _) => changed(toggle.Value));

    private void OpenSettings(Drover.Contracts.Models.ModelConnectionSummary connection, Drover.Contracts.Models.ModelCatalogResponse entry)
    {
        model.OpenSettings(connection, entry);
        settingsSheet.Title = entry.DisplayName;
        modelId.Text = entry.Model;
        modelId.Shown(entry.DisplayName != entry.Model);
        UpdateSettingsForm();
        settingsSheet.Open = true;
        settingsSheet.DispatcherQueue.TryEnqueue(() => contextField.TakeFocus());
    }

    private void UpdateSettingsForm()
    {
        var form = model.Settings;
        var busy = model.SettingsBusy;
        settingsIntro.Text = form.Intro;
        ShowNumber(contextField, form.ContextSize, nameof(ModelSettingsForm.ContextSize), "contextSize", busy);
        ShowNumber(outputField, form.MaxOutputSize, nameof(ModelSettingsForm.MaxOutputSize), "maxOutputSize", busy);
        ShowSwitch(toolsSwitch, form.ToolCalling, "toolCalling", busy);
        ShowSwitch(visionSwitch, form.Vision, "vision", busy);
        ShowSwitch(reasoningSwitch, form.Reasoning, "reasoning", busy);
        ShowSwitch(structuredSwitch, form.StructuredOutput, "structuredOutput", busy);
        ShowSwitch(imageSwitch, form.ImageGeneration, "imageGeneration", busy);
        var shown = form.ShowsEfforts ? Visibility.Visible : Visibility.Collapsed;
        effortsLabel.Visibility = shown;
        efforts.Visibility = shown;

        foreach (var (level, toggle) in effortSwitches)
        {
            ShowSwitch(toggle, form.Efforts.Contains(level), "reasoningEfforts", busy);
        }

        ShowNumber(inputPriceField, form.InputPrice, nameof(ModelSettingsForm.InputPrice), "inputPerMillion", busy);
        ShowNumber(outputPriceField, form.OutputPrice, nameof(ModelSettingsForm.OutputPrice), "outputPerMillion", busy);
        ShowNumber(cachedPriceField, form.CachedPrice, nameof(ModelSettingsForm.CachedPrice), "cachedInputPerMillion", busy);
        currencyField.Disabled = busy;
        currencyField.Error = form.Problems.GetValueOrDefault(nameof(ModelSettingsForm.Currency));

        if (currencyField.Value != form.Currency)
        {
            currencyField.Value = form.Currency;
        }

        settingsProblem.Text = model.SettingsProblem;
        settingsBusy.Text = busy ? "Saving settings." : string.Empty;
        settingsBusy.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
        useProvidersValues.Visibility = form.OffersUseProvidersValues ? Visibility.Visible : Visibility.Collapsed;
        useProvidersValues.IsEnabled = !busy;
        saveSettings.IsEnabled = !busy;
        clearBody.Text = form.UseProvidersValuesBody;
        keepThem.IsEnabled = !busy;
        removeSettings.IsEnabled = !busy;
    }

    private void ShowNumber(Field field, string value, string problem, string member, bool busy)
    {
        field.Disabled = busy;
        field.Error = model.Settings.Problems.GetValueOrDefault(problem);
        field.Hint = model.Settings.Caption(member);

        if (field.Value != value)
        {
            field.Value = value;
        }
    }

    private void ShowSwitch(Switch toggle, bool on, string member, bool busy)
    {
        toggle.IsEnabled = !busy;
        toggle.About = model.Settings.Caption(member);

        if (toggle.Value != on)
        {
            toggle.Value = on;
        }
    }

    private UIElement Empty()
    {
        if (!model.CanEdit)
        {
            return Styles.Text(
                "This space has no model connections yet. A space owner or admin can add one.",
                "DvTextSecondary");
        }

        var empty = new EmptyState
        {
            Title = "No model connection yet",
            Cause = "Bots need a model. Add a connection, then choose it from a bot's Model section.",
            ActionLabel = "Add a model connection",
        };
        empty.Action += (_, _) => OpenAddSheet();
        return empty;
    }

    private void OpenAddSheet()
    {
        model.StartAdding();
        UpdateAddForm();
        addSheet.Open = true;
        addSheet.DispatcherQueue.TryEnqueue(() => nameField.TakeFocus());
    }

    private Task CancelAdd()
    {
        CloseAdd();
        return Task.CompletedTask;
    }

    private void CloseAdd()
    {
        if (model.Adding || model.ApiKey.Length > 0)
        {
            model.CancelAdding();
        }

        UpdateAddForm();
    }

    private Task CancelReplace()
    {
        CloseReplace();
        return Task.CompletedTask;
    }

    private void CloseReplace()
    {
        if (model.Replacing is not null)
        {
            model.CancelReplacing();
        }

        UpdateReplaceForm();
    }

    private void CloseAll()
    {
        model.CancelAdding();
        model.CancelReplacing();
        UpdateAddForm();
        UpdateReplaceForm();
    }

    private void UpdateAddForm()
    {
        var busy = model.AddingBusy;
        var providers = model.Named;
        IReadOnlyList<SelectOption> options = [.. providers.Options.Select(option => new SelectOption(option.Value, option.Label))];
        if (!provider.Options.SequenceEqual(options))
        {
            provider.Options = options;
        }

        if (provider.Value != providers.Choice)
        {
            provider.Value = providers.Choice;
        }

        if (!providerSegments.Options.SequenceEqual(providers.Options))
        {
            providerSegments.Options = providers.Options;
        }

        if (providerSegments.Value != providers.Choice)
        {
            providerSegments.Value = providers.Choice;
        }

        provider.Disabled = providerSegments.Disabled = busy;
        var list = providers.UsesList || (providers.ShowsChoice && nameField.ActualWidth > 0 && providerSegments.MinimumWidth > nameField.ActualWidth);
        provider.Visibility = providers.ShowsChoice && list ? Visibility.Visible : Visibility.Collapsed;
        providerSegments.Visibility = providers.ShowsChoice && !list ? Visibility.Visible : Visibility.Collapsed;
        onlyKind.Text = providers.OnlyKindWords ?? string.Empty;
        onlyKind.Visibility = providers.OnlyKindWords is null ? Visibility.Collapsed : Visibility.Visible;
        baseUrlField.Hint = providers.AddressHint;
        baseUrlField.Error = model.AddressProblem;
        keyField.Error = model.AddKeyProblem;
        providersLoading.Visibility = providers.ShowsLoading ? Visibility.Visible : Visibility.Collapsed;
        providersFailed.Title = providers.StateTitle;
        providersFailed.Cause = providers.StateCause;
        providersFailed.Visibility = providers.ShowsState ? Visibility.Visible : Visibility.Collapsed;
        var form = providers.ShowsForm ? Visibility.Visible : Visibility.Collapsed;
        nameField.Visibility = form;
        reach.Text = providers.ReachNote ?? string.Empty;
        reach.Visibility = providers.ReachNote is null ? Visibility.Collapsed : Visibility.Visible;
        changeAddress.Visibility = providers.OffersAddressChange ? Visibility.Visible : Visibility.Collapsed;
        keyField.Label = providers.KeyLabel;
        keyField.Visibility = providers.ShowsKey ? Visibility.Visible : Visibility.Collapsed;
        keyLink.Text = providers.KeyLinkText ?? string.Empty;
        keyLink.Address = providers.KeyLinkAddress;
        keyLink.Visibility = providers.KeyLinkText is null || !providers.ShowsKey ? Visibility.Collapsed : Visibility.Visible;
        nameField.Value = model.Name;
        nameField.Disabled = busy;
        baseUrlField.Value = model.BaseUrl;
        baseUrlField.Disabled = busy;
        keyField.Value = model.ApiKey;
        keyField.Disabled = busy;
        keyField.Hint = providers.KeyHint;
        baseUrlField.Visibility = providers.ShowsAddress ? Visibility.Visible : Visibility.Collapsed;
        blankField.Visibility = providers.ShowsBlank ? Visibility.Visible : Visibility.Collapsed;
        blankField.Label = providers.Blank?.Label ?? string.Empty;
        blankField.Error = model.AddressProblem;
        blankField.Disabled = busy;
        if (blankField.Value != providers.BlankValue)
        {
            blankField.Value = providers.BlankValue;
        }

        addProblem.Text = model.AddProblem;
        addBusy.Text = busy ? "Adding connection." : string.Empty;
        addBusy.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
        cancelAdd.IsEnabled = !busy;
        addButton.IsEnabled = providers.ShowsForm && !busy;
        UpdateSignInForm();
    }

    /// <summary>A sign-in kind in "Add a connection" is one line, one sentence for where it stands, and one button.</summary>
    private void UpdateSignInForm()
    {
        var shown = model.ShowsSignIn && model.SigningInTo is null;
        var flow = model.SignIn;
        var hidden = shown ? Visibility.Collapsed : Visibility.Visible;
        nameField.Visibility = hidden;
        addButton.Visibility = hidden;

        if (shown)
        {
            blankField.Visibility = baseUrlField.Visibility = keyField.Visibility = keyLink.Visibility = changeAddress.Visibility = Visibility.Collapsed;
        }

        planLine.Text = flow.PlanLine;
        planLine.Visibility = shown && flow.Stage is ModelSignInStage.Ready ? Visibility.Visible : Visibility.Collapsed;
        signInState.Refresh(shown, takeFocus: addSheet.Open);
    }

    /// <summary>A drawing of the sign-in's state whose main action is the screen's own.</summary>
    private ModelSignInPanel SignInPanel(bool stretch) =>
        new(model.SignIn, () =>
        {
            Run(() => model.ActOnSignIn(ModelSignInPanel.OpenApprovalPage));
            return Task.CompletedTask;
        }, stretch, ButtonKind.Primary);

    private void UpdateReplaceForm()
    {
        var busy = model.ChangePending;
        newKeyField.Value = model.Replacing is null ? string.Empty : model.NewKey;
        newKeyField.Disabled = busy;
        replaceProblem.Text = model.KeyProblem;
        replaceBusy.Text = busy ? "Saving key." : string.Empty;
        replaceBusy.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
        cancelReplace.IsEnabled = !busy;
        saveKey.IsEnabled = !busy && model.Replacing is not null;
    }

    private void ChooseProvider(string? chosen)
    {
        if (chosen is { Length: > 0 } && chosen != model.Named.Choice)
        {
            model.ChooseProvider(chosen);
            UpdateAddForm();
        }
    }

    private Drover.Contracts.Models.ModelConnectionSummary? Replacing() =>
        model.Replacing is { } id ? model.Connections?.FirstOrDefault(connection => connection.Id == id) : null;

    private Task ReplaceKey()
    {
        var connection = Replacing();
        return connection is null ? Task.CompletedTask : model.ReplaceKey(connection);
    }

    private void OpenReplace(Drover.Contracts.Models.ModelConnectionSummary connection)
    {
        model.StartReplacing(connection);
        replaceDialog.Title = $"Replace the key for {connection.Name}";
        UpdateReplaceForm();
        replaceDialog.Open = true;
        replaceDialog.DispatcherQueue.TryEnqueue(() => newKeyField.TakeFocus());
    }

    private ListCard Connection(Drover.Contracts.Models.ModelConnectionSummary connection, ListCard card)
    {
        var status = model.StatusOf(connection);
        var badge = new Badge { Text = status.Words, Kind = status.Kind, Wraps = true };
        card.Title = connection.Name;
        card.Facts = model.SignInFacts(connection) ?? model.Facts(connection);
        card.Status = connection.LastCheckedAt is { } at
            ? PageParts.Row(badge, Styles.Text($"Checked {at.ToLocalTime():d MMM yyyy, HH:mm}", "DvTextCaption"))
            : badge;
        var shown = model.ShownCatalog == connection.Id;
        card.Trailing = CardMenu(connection, card.Trailing as Menu);
        card.SetDisclosure($"Models for {connection.Name}", shown, shown || !model.ChangePending, expand =>
        {
            if (expand)
            {
                Run(() => model.ShowCatalog(connection));
            }
            else
            {
                HideCatalog();
            }
        });

        var beneath = PageParts.Column();
        if (model.OffWords(connection) is { } off)
        {
            beneath.Children.Add(Styles.Text(off, "DvTextSecondary"));
        }

        if (model.Problems.TryGetValue(connection.Id, out var problem))
        {
            beneath.Children.Add(new StatusNote { Kind = NoteKind.Danger, Text = problem });
        }

        AddSignIn(beneath, connection);

        if (shown)
        {
            if (model.Catalog is { Count: > 0 } catalog)
            {
                catalogList ??= new();
                catalogList.Show(catalog, model.CanEdit ? entry => OpenSettings(connection, entry) : null,
                    model.ChangePending);
                beneath.Children.Add(catalogList);
            }
            else if (model.Catalog is not null)
            {
                beneath.Children.Add(Styles.Text(
                    "This connection does not list any models. Enter a model ID in the bot's Model section.",
                    "DvTextSecondary"));
            }
            else if (model.Busy == connection.Id)
            {
                beneath.Children.Add(PageParts.Waiting("Loading models."));
            }
        }

        card.Beneath = beneath.Children.Count > 0 ? beneath : null;
        return card;
    }

    /// <summary>
    /// A sign-in connection's card: "Manage usage" while the caller's own sign-in is in use and the provider has the
    /// page, its one action while it has ended or was never made, and the sign-in's state when it was started here.
    /// </summary>
    private void AddSignIn(Panel beneath, Drover.Contracts.Models.ModelConnectionSummary connection)
    {
        if (connection.SignIn is not { } own)
        {
            return;
        }

        if (own.Status == Drover.Contracts.Models.ModelSignInStatuses.Active && model.SignInKindOf(connection)?.UsagePage is { } page
            && Uri.TryCreate(page, UriKind.Absolute, out var address) && address.Scheme == Uri.UriSchemeHttps)
        {
            beneath.Children.Add(new Link { Text = "Manage usage", Address = page, MinHeight = Targets.Minimum });
        }

        if (model.SigningInTo == connection.Id)
        {
            cardSignIn = SignInPanel(stretch: false);
            beneath.Children.Add(cardSignIn);
            return;
        }

        if (model.SignInActionWords(connection) is { } words)
        {
            beneath.Children.Add(PageParts.Action(words, () => model.SignInAgain(connection, ModelSignInPanel.OpenApprovalPage), Refresh, !model.ChangePending, ButtonKind.Primary));
        }
    }

    private Menu? CardMenu(Drover.Contracts.Models.ModelConnectionSummary connection, Menu? previous)
    {
        var menu = previous ?? new Menu
        {
            Label = "More",
            Margin = new(0, 0, Tokens.Number("DvSpace2"), 0),
            VerticalAlignment = VerticalAlignment.Center,
            TriggerIcon = IconName.More,
            ShowTriggerLabel = false,
        };
        menu.AccessibleLabel = $"More for {connection.Name}";
        menu.Items.Clear();
        var enabled = !model.ChangePending;

        // Keep management actions separate from the row that opens the catalog.
        if (model.CanEdit && model.ShownCatalog == connection.Id)
        {
            menu.Items.Add(PageParts.MenuEntry(IconName.Regenerate, "Refresh models", () => Run(() => model.RefreshCatalog(connection)), enabled));
        }

        if (model.CanEdit && connection.SignIn is null)
        {
            menu.Items.Add(PageParts.MenuEntry(IconName.Edit, "Replace key", () => OpenReplace(connection), enabled));
        }

        if (connection.SignIn is { Status: Drover.Contracts.Models.ModelSignInStatuses.Active }
            && model.SignInKindOf(connection) is not null && !model.IsOff(connection))
        {
            menu.Items.Add(PageParts.MenuEntry(IconName.Account, "Sign in again", () => Run(() => model.SignInAgain(connection, ModelSignInPanel.OpenApprovalPage)), enabled));
        }

        if (model.CanEdit)
        {
            menu.Items.Add(PageParts.MenuEntry(IconName.Check, "Test connection", () => Run(() => model.Test(connection)), enabled));
        }

        // Signing out removes the caller's own sign-in and asks nothing.
        if (connection.SignIn is { Status: not Drover.Contracts.Models.ModelSignInStatuses.None })
        {
            menu.Items.Add(PageParts.MenuEntry(IconName.Account, "Sign out", () => Run(() => model.SignOut(connection)), enabled, removes: true));
        }

        if (model.CanEdit)
        {
            menu.Items.Add(PageParts.MenuEntry(IconName.Remove, "Remove", () =>
            {
                removing = connection;
                removeDialog.Title = $"Remove {connection.Name}?";
                removeBody.Text = connection.SignIn is not null
                    ? "This removes the connection from the space and deletes your saved sign-in from this server."
                    : connection.HasKey ? "Its key is deleted from this server." : "This removes the connection from the space.";
                AutomationProperties.SetName(removalWarning, removeBody.Text);
                removalWarning.IsTabStop = true;
                removeProblem.Text = null;
                removeDialog.Open = true;
            }, enabled, removes: true));
        }

        return menu.Items.Count > 0 ? menu : null;
    }

    private Task CancelRemoval()
    {
        removeDialog.Open = false;
        return Task.CompletedTask;
    }

    private async Task RemoveConnection()
    {
        if (removing is not { } connection || model.ChangePending)
        {
            return;
        }

        await model.Remove(connection);
        if (model.Problems.TryGetValue(connection.Id, out var problem))
        {
            removeProblem.Text = problem;
            return;
        }

        removeDialog.Open = false;
        removing = null;
    }

    private void HideCatalog()
    {
        model.HideCatalog();
        Refresh();
    }

    private void Run(Func<Task> work)
    {
        var pending = work();
        Refresh();
        _ = Finish(pending);
    }

    private async Task Finish(Task pending)
    {
        try
        {
            await pending;
        }
        catch (Exception exception)
        {
            logger.LogError(exception, "An action on the model connections page failed");
        }
        finally
        {
            Refresh();
        }
    }

    #endregion
}
