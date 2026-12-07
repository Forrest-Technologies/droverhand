namespace Drover.Presentation.ViewModels;

/// <summary>
/// The space's phone providers, unique per provider kind: which providers are connected, whether each key is stored,
/// what the last test said, and which plain-language tools each ready provider adds to the space.
/// </summary>
public sealed class PhoneConnectionViewModel(DroverApi api, SessionState session, ILogger<PhoneConnectionViewModel> logger)
{
    #region Private Fields

    private Guid? loadedSpace;

    #endregion

    #region Properties

    public PhoneConnectionViewResponse? State { get; private set; }

    public IReadOnlyList<PhoneConnectionResponse> Connections => State?.Connections ?? [];

    public bool PhoneCallsAllowed => State?.PhoneCallsAllowed is true;

    public IReadOnlyList<PhoneConnectionKindResponse> Kinds => State?.Kinds ?? [];

    /// <summary>Provider kinds offered by this server that are not yet connected in this space.</summary>
    public IReadOnlyList<PhoneConnectionKindResponse> AvailableKinds =>
        [.. Kinds.Where(kind => !Connections.Any(connection => connection.Kind == kind.Kind))];

    /// <summary>The provider choices shown in the connect sheet: unconnected kinds, plus the active kind if a failed test kept the sheet open.</summary>
    public IReadOnlyList<PhoneConnectionKindResponse> ConnectChoices =>
        AvailableKinds.Any(kind => kind.Kind == Kind) || Provider is not { } current
            ? AvailableKinds
            : [current, .. AvailableKinds];

    /// <summary>Plain-language tools offered to bots by ready phone connections in this space.</summary>
    public IReadOnlyList<string> OfferedTools =>
        PhoneCallsAllowed
            ? [.. Connections
                .Where(connection => connection.Status is "ready")
                .SelectMany(connection => connection.Tools)
                .Distinct(StringComparer.Ordinal)]
            : [];

    public PhoneConnectionKindResponse? Provider => Kinds.FirstOrDefault(kind => kind.Kind == Kind);

    public IReadOnlyList<string> SelectedKindTools => Provider?.Tools ?? [];

    public string Kind { get; private set; } = string.Empty;

    public bool CanEdit => State is not null && loadedSpace is not null
        && session.Space is { Role: "owner" or "admin" } space && space.Id == loadedSpace
        && PhoneCallsAllowed;

    public bool CanConnect => CanEdit && AvailableKinds.Count > 0;

    public bool CanTest => CanEdit && Connections.Count > 0;

    public bool CanReplaceKey => CanEdit && Connections.Count > 0;

    public string? KeyHint => Provider?.KeyHint;

    public string Key { get; set; } = string.Empty;

    public string NewKey { get; set; } = string.Empty;

    public bool Editing { get; private set; }

    public PhoneConnectionResponse? Replacing { get; private set; }

    public PhoneConnectionResponse? Disconnecting { get; private set; }

    public bool Busy { get; private set; }

    public string? BusyWords { get; private set; }

    public string? LoadProblem { get; private set; }

    public string? Problem { get; private set; }

    public string? TestMessage { get; private set; }

    #endregion

    #region Public Methods

    public async Task Open()
    {
        if (await session.Load() is not null)
        {
            await Load();
        }
    }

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
            var state = await api.GetPhoneConnections(space.Id);
            if (session.Space?.Id == space.Id && loadedSpace == space.Id)
            {
                State = state;
                Kind = DefaultKind();
            }
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogWarning("Phone connections could not be loaded ({ExceptionType})", failure.GetType().Name);
            LoadProblem = Failures.Sentence(failure, "Check that the server is running.");
        }
    }

    /// <summary>The plain-language tools <paramref name="connection"/> adds while ready, or empty when it is not ready.</summary>
    public IReadOnlyList<string> ToolsFor(PhoneConnectionResponse connection) =>
        PhoneCallsAllowed && connection.Status is "ready" ? connection.Tools : [];

    /// <summary>The plain-language tools a ready connection of <paramref name="kind"/> adds.</summary>
    public IReadOnlyList<string> ToolsForKind(string kind) =>
        Kinds.FirstOrDefault(option => option.Kind == kind)?.Tools ?? [];

    /// <summary>One-line summary for the Phone app entry on the tool connections page.</summary>
    public string SummaryFacts()
    {
        if (State is null)
        {
            return "Connect a phone provider so bots can place and check calls.";
        }

        if (!PhoneCallsAllowed)
        {
            return "Phone calls are turned off on this server.";
        }

        var ready = Connections.Where(connection => connection.Status is "ready").ToList();
        if (ready.Count > 0)
        {
            var names = string.Join(", ", ready.Select(connection => connection.DisplayName));
            var tools = OfferedTools;
            return tools.Count > 0 ? $"{names} · {string.Join(", ", tools)}" : names;
        }

        if (Connections.Count > 0)
        {
            var names = string.Join(", ", Connections.Select(connection => connection.DisplayName));
            return $"{names} · Test the connection to offer phone tools.";
        }

        return "Connect a phone provider so bots can place and check calls.";
    }

    public void OpenConnect()
    {
        if (!CanConnect || Busy)
        {
            return;
        }

        Editing = true;
        Key = string.Empty;
        Kind = AvailableKinds[0].Kind;
        Problem = null;
    }

    public void ChooseKind(string kind)
    {
        if (!Editing || Busy || Kind == kind || !ConnectChoices.Any(option => option.Kind == kind))
        {
            return;
        }

        Kind = kind;
        Key = string.Empty;
        Problem = null;
    }

    public Task ConnectAndTest() => !CanEdit || !Editing || string.IsNullOrWhiteSpace(Kind)
        ? Task.CompletedTask
        : Change("Testing the phone connection.", async space =>
        {
            var saved = Connections.Any(existing => existing.Kind == Kind)
                ? await api.ReplacePhoneConnectionKey(space, Kind, new(Key.Trim()))
                : await api.ConnectPhoneConnection(space, new(Kind, KeyOrNull(Key)));
            Key = string.Empty;
            UpsertConnection(saved);

            if (session.Space?.Id == space && await TestConnection(space, saved.Kind))
            {
                CloseConnect();
            }
        });

    public Task Test(string kind) => !CanEdit || !Connections.Any(connection => connection.Kind == kind)
        ? Task.CompletedTask
        : Change("Testing the phone connection.", space => TestConnection(space, kind));

    public Task OpenReplacement(PhoneConnectionResponse connection)
    {
        if (CanEdit && !Busy && Connections.Any(item => item.Kind == connection.Kind))
        {
            Problem = null;
            NewKey = string.Empty;
            Replacing = connection;
        }

        return Task.CompletedTask;
    }

    public Task ReplaceKey() => !CanEdit || Replacing is not { } target
        ? Task.CompletedTask
        : Change("Saving the new key.", async space =>
        {
            UpsertConnection(await api.ReplacePhoneConnectionKey(space, target.Kind, new(NewKey.Trim())));
            NewKey = string.Empty;
            Replacing = null;
        });

    public Task OpenDisconnect(PhoneConnectionResponse connection)
    {
        if (CanEdit && !Busy && Connections.Any(item => item.Kind == connection.Kind))
        {
            Problem = null;
            Disconnecting = connection;
        }

        return Task.CompletedTask;
    }

    public Task Disconnect() => !CanEdit || Disconnecting is not { } target
        ? Task.CompletedTask
        : Change("Disconnecting the phone provider.", async space =>
        {
            await api.DisconnectPhoneConnection(space, target.Kind);
            RemoveConnection(target.Kind);
            Disconnecting = null;
        });

    public void CloseConnect()
    {
        if (Editing)
        {
            Editing = false;
            Key = string.Empty;
            Problem = null;
        }
    }

    public void CloseReplacement()
    {
        if (Replacing is not null)
        {
            Replacing = null;
            NewKey = string.Empty;
            Problem = null;
        }
    }

    public void CloseDisconnect()
    {
        if (Disconnecting is not null)
        {
            Disconnecting = null;
            Problem = null;
        }
    }

    #endregion

    #region Private Methods

    private string DefaultKind()
    {
        var available = AvailableKinds;
        if (available.Count > 0)
        {
            return available[0].Kind;
        }

        return Kinds.Count > 0 ? Kinds[0].Kind : string.Empty;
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
            logger.LogWarning("The phone connection request failed ({ExceptionType})", failure.GetType().Name);
            Problem = Failures.Sentence(failure, "Check that the server is running.");
        }
        finally
        {
            BusyWords = null;
            Busy = false;
        }
    }

    private async Task<bool> TestConnection(Guid space, string kind)
    {
        TestMessage = null;
        var result = await api.TestPhoneConnection(space, kind);
        UpsertConnection(result.Connection);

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

    private void UpsertConnection(PhoneConnectionResponse connection)
    {
        if (State is not { } state)
        {
            return;
        }

        List<PhoneConnectionResponse> next = [.. state.Connections];
        var index = next.FindIndex(existing => existing.Kind == connection.Kind);

        if (index >= 0)
        {
            next[index] = connection;
        }
        else
        {
            next.Add(connection);
        }

        State = state with { Connections = next };
        TestMessage = null;
    }

    private void RemoveConnection(string kind)
    {
        if (State is not { } state)
        {
            return;
        }

        State = state with
        {
            Connections = [.. state.Connections.Where(existing => existing.Kind != kind)],
        };
        TestMessage = null;
    }

    private static string? KeyOrNull(string input) => string.IsNullOrWhiteSpace(input) ? null : input.Trim();

    #endregion
}
