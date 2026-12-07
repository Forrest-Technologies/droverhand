namespace Drover.Presentation.ViewModels;

/// <summary>The space's decision model and the setup for checking rules written as sentences.</summary>
public sealed class RuleChecksViewModel(DroverApi api, SessionState session, ILogger<RuleChecksViewModel> logger)
{
    #region Private Fields

    private Guid? loadedSpace;

    #endregion

    #region Properties

    public DecisionModelState? State { get; private set; }

    public DecisionModelResponse? Connection => State?.Connection;

    public DecisionModelKindResponse? Provider { get; private set; }

    public bool CanEdit => State is { JudgedRulesAllowed: true } && loadedSpace is not null
        && session.Space is { Role: "owner" or "admin" } space && space.Id == loadedSpace;

    public bool CanConfigure => CanEdit && State is { Kinds.Count: > 0 }
        && Connection is not { Status: "ready" };

    public bool CanTest => CanEdit && State is { Connection: { } connection } state
        && state.Kinds.Any(kind => kind.Kind == connection.Kind);

    public bool CanReplaceKey => CanEdit && State is { Connection: { } connection } state
        && state.Kinds.Any(kind => kind.Kind == connection.Kind && kind.KeyRule is "required" or "optional");

    public bool ShowsAddress => Provider?.AddressRule is "address";

    public bool ShowsAccount => Provider?.AddressRule is "account";

    public IReadOnlyList<string> ModelChoices => Provider?.ModelChoices ?? [];

    public string AddressLabel => Provider?.AddressLabel ?? "Address";

    public string? KeyLabel => Provider?.KeyRule switch
    {
        "required" => Provider.KeyLabel ?? "API key",
        "optional" => $"{Provider.KeyLabel ?? "API key"} (optional)",
        _ => null,
    };

    public string? Disclosure => Provider is { } provider
        ? $"A check sends the action a bot is about to take, your recent messages in that conversation, and the rule to {provider.DisplayName}."
        : null;

    public string Address { get; set; } = string.Empty;

    public string Account { get; set; } = string.Empty;

    public string Key { get; set; } = string.Empty;

    public string Model { get; set; } = string.Empty;

    public string NewKey { get; set; } = string.Empty;

    public bool Editing { get; private set; }

    public bool Replacing { get; private set; }

    public bool ConfirmingDisconnect { get; private set; }

    public bool Busy { get; private set; }

    public string? BusyWords { get; private set; }

    public string? LoadProblem { get; private set; }

    public string? Problem { get; private set; }

    public string? TestMessage { get; private set; }

    public string DisconnectWords => State?.JudgedRules switch
    {
        1 => "1 rule will stop being checked.",
        > 1 and var count => $"{count:N0} rules will stop being checked.",
        _ => "No rules will stop being checked.",
    };

    #endregion

    #region Public Methods

    public async Task Load()
    {
        if (session.Space is not { } space || Busy)
        {
            return;
        }

        loadedSpace = space.Id;
        State = null;
        LoadProblem = null;
        try
        {
            var state = await api.GetDecisionModel(space.Id);
            if (session.Space?.Id == space.Id && loadedSpace == space.Id)
            {
                State = state;
            }
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogWarning("Rule checks could not be loaded ({ExceptionType})", failure.GetType().Name);
            LoadProblem = Failures.Sentence(failure, "Check that the server is running.");
        }
    }

    public void OpenConfiguration()
    {
        if (!CanConfigure || Busy || State is not { } state)
        {
            return;
        }

        Editing = true;
        if (state.Connection is { } connection
            && state.Kinds.Any(kind => kind.Kind == connection.Kind))
        {
            ChooseProvider(connection.Kind);
            Address = connection.Address ?? string.Empty;
            Account = connection.Account ?? string.Empty;
            Model = connection.Model;
        }
        else
        {
            ChooseProvider(state.Kinds[0].Kind);
        }
    }

    public void ChooseProvider(string kind)
    {
        if (!Editing || Busy || Provider?.Kind == kind
            || State?.Kinds.FirstOrDefault(option => option.Kind == kind) is not { } provider)
        {
            return;
        }

        Provider = provider;
        Address = string.Empty;
        Account = string.Empty;
        Key = string.Empty;
        Model = provider.DefaultModel ?? (provider.ModelChoices is { Count: > 0 } choices ? choices[0] : string.Empty);
        Problem = null;
    }

    public Task ConnectAndTest() => !CanConfigure || !Editing || Provider is not { } provider
        ? Task.CompletedTask
        : Change("Testing the decision model.", async space =>
        {
            var saved = await api.SetDecisionModel(space, RequestFor(provider));
            SetConnection(saved);

            if (session.Space?.Id == space && await TestConnection(space))
            {
                CloseConfiguration();
            }
        });

    public Task Test() => !CanTest
        ? Task.CompletedTask
        : Change("Testing the decision model.", space => TestConnection(space));

    public void OpenReplacement()
    {
        if (CanReplaceKey && !Busy)
        {
            Problem = null;
            NewKey = string.Empty;
            Replacing = true;
        }
    }

    public Task ReplaceKey() => !CanReplaceKey || !Replacing
        ? Task.CompletedTask
        : Change("Saving the new key.", async space =>
        {
            SetConnection(await api.ReplaceDecisionModelKey(space, new(Value(NewKey))));
            CloseReplacement();
        });

    public Task OpenDisconnect() => Connection is null
        ? Task.CompletedTask
        : Change("Checking which rules use this connection.", async space =>
        {
            var before = Connection;
            State = await api.GetDecisionModel(space);
            if (before != Connection)
            {
                TestMessage = null;
            }

            ConfirmingDisconnect = CanEdit && Connection is not null;
        });

    public Task Disconnect() => !ConfirmingDisconnect
        ? Task.CompletedTask
        : Change("Disconnecting the decision model.", async space =>
        {
            await api.DisconnectDecisionModel(space);
            SetConnection(null);
            CloseDisconnect();
        });

    public void CloseConfiguration()
    {
        if (Editing)
        {
            Editing = false;
            Provider = null;
            Address = string.Empty;
            Account = string.Empty;
            Key = string.Empty;
            Model = string.Empty;
            Problem = null;
        }
    }

    public void CloseReplacement()
    {
        if (Replacing)
        {
            Replacing = false;
            NewKey = string.Empty;
            Problem = null;
        }
    }

    public void CloseDisconnect()
    {
        if (ConfirmingDisconnect)
        {
            ConfirmingDisconnect = false;
            Problem = null;
        }
    }

    #endregion

    #region Private Methods

    private SetDecisionModelRequest RequestFor(DecisionModelKindResponse provider)
    {
        var address = ShowsAddress ? Value(Address) : null;
        var account = ShowsAccount ? Value(Account) : null;
        var name = Value(Model);
        var price = Connection is { } existing && existing.Kind == provider.Kind && existing.Address == address
            && existing.Account == account && existing.Model == name ? existing.InputPricePerMillion : null;
        return new(provider.Kind, address, account, name, KeyLabel is not null ? Value(Key) : null, price);
    }

    private async Task Change(string words, Func<Guid, Task> work)
    {
        if (!CanEdit || Busy || loadedSpace is not { } space)
        {
            return;
        }

        Busy = true;
        BusyWords = words;
        Problem = null;
        try
        {
            await work(space);
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogWarning("The decision model request failed ({ExceptionType})", failure.GetType().Name);
            Problem = Failures.Sentence(failure, "Check that the server is running.");
        }
        finally
        {
            BusyWords = null;
            Busy = false;
        }
    }

    private async Task<bool> TestConnection(Guid space)
    {
        TestMessage = null;
        var result = await api.TestDecisionModel(space);
        SetConnection(result.Connection);

        if (result.Succeeded)
        {
            TestMessage = result.Message;
        }
        else
        {
            Problem = result.Message;
        }

        return result.Succeeded;
    }

    private void SetConnection(DecisionModelResponse? connection)
    {
        if (State is { } state)
        {
            State = state with { Connection = connection };
            TestMessage = null;
        }
    }

    private static string? Value(string input) => string.IsNullOrWhiteSpace(input) ? null : input.Trim();

    #endregion
}
