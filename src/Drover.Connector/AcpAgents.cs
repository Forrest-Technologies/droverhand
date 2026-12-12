namespace Drover.Connector;

/// <summary>
/// The ACP client of the connector: starts the agent programs the person named on this computer and hands them a
/// job's prompt. It keeps one agent process and session per agent, conversation and folder while it runs, at most
/// <paramref name="maxProcesses"/> at once, one prompt at a time in each. It advertises no file system or terminal and
/// gives no MCP servers, so the agent works with its own tools. A permission request is answered with the
/// <c>allow_once</c> option, never <c>allow_always</c>. Thoughts never leave the computer. It remembers each
/// session's id, and after a restart or an idle close asks an agent that advertises <c>loadSession</c> to load it.
/// </summary>
public sealed class AcpAgents(
    IReadOnlyList<AgentCommand> agents,
    Func<AgentCommand, string, AgentChannel> start,
    ILogger logger,
    TimeProvider? clock = null,
    string? sessionsFile = null,
    int maxProcesses = AcpAgents.MaxProcesses) : IAsyncDisposable
{
    #region Private Fields

    private readonly Dictionary<(string Agent, string Conversation, string Folder), AgentSession> sessions = [];

    private readonly Lock gate = new();

    private readonly TimeProvider time = clock ?? TimeProvider.System;

    private readonly AgentSessionBook remembered = new(sessionsFile, logger);

    private readonly int capacity = maxProcesses > 0
        ? maxProcesses
        : throw new ArgumentOutOfRangeException(nameof(maxProcesses));

    private bool stopped;

    #endregion

    #region Constants

    public const int MaxProcesses = 4;

    public const int ProtocolVersion = 1;

    /// <summary>The JSON-RPC error an ACP agent answers with when it needs its person to sign in.</summary>
    public const int AuthRequired = -32000;

    public const string SignInSentence = "Sign in to the agent on that computer, then try again.";

    public const string NoAgentSentence = "This computer has no agent. Its person can name one where the connector runs.";

    public const string BusySentence = "That agent is still working on an earlier prompt in this conversation. Wait for it, then try again.";

    public const string TooManySentence = "This computer already runs four agents. Wait for one to finish, then try again.";

    public const string StoppingSentence = "The connector on this computer is stopping.";

    public const string RefusalSentence = "The agent refused.";

    public const string TimedOutSentence = "The agent did not finish within its time limit, so it was stopped.";

    public static readonly TimeSpan IdleAfter = TimeSpan.FromMinutes(15);

    public static readonly TimeSpan CancelGrace = TimeSpan.FromSeconds(10);

    #endregion

    #region Properties

    /// <summary>The names the connector reports.</summary>
    public IReadOnlyList<string> Names => [.. agents.Select(agent => agent.Name)];

    /// <summary>How many agent processes run now.</summary>
    public int Running
    {
        get
        {
            lock (gate)
            {
                return sessions.Count;
            }
        }
    }

    #endregion

    #region Public Methods

    public static string UnknownSentence(string name) => $"This computer has no agent called {name}.";

    public static string VersionSentence(string version) =>
        $"The agent speaks ACP version {version}, and this connector speaks version {ProtocolVersion}. Update one of them.";

    /// <summary>
    /// Sends <paramref name="job"/>'s prompt to its agent in <paramref name="folder"/>, an offered folder already
    /// resolved, and streams the agent's message and activity to <paramref name="output"/>. A cancel sends
    /// <c>session/cancel</c>, waits <see cref="CancelGrace"/>, stops the process, and throws.
    /// </summary>
    public async Task<LocalJobOutcome> Prompt(
        LocalAgentJob job,
        string folder,
        Func<string, string, Task> output,
        CancellationToken cancellationToken)
    {
        var agent = job.Agent is null
            ? (agents.Count > 0 ? agents[0] : null)
            : agents.FirstOrDefault(candidate => string.Equals(candidate.Name, job.Agent, StringComparison.OrdinalIgnoreCase));

        if (agent is null)
        {
            return Error(job.Agent is null ? NoAgentSentence : UnknownSentence(job.Agent));
        }

        if (string.IsNullOrWhiteSpace(job.Prompt) || job.Prompt.Length > ConnectorLimits.MaxPromptCharacters)
        {
            return Error($"A prompt is needed, at most {ConnectorLimits.MaxPromptCharacters} characters long.");
        }

        var key = (agent.Name, job.Conversation, folder);
        AgentSession session;

        lock (gate)
        {
            if (stopped)
            {
                return Error(StoppingSentence);
            }

            if (sessions.TryGetValue(key, out var found))
            {
                if (found.Busy)
                {
                    return Error(BusySentence);
                }

                found.Idle?.Dispose();
                session = found;
            }
            else
            {
                if (sessions.Count >= capacity)
                {
                    return Error(capacity == MaxProcesses
                        ? TooManySentence
                        : $"This computer has reached its agent limit of {capacity} for this start. Try again later.");
                }

                session = new AgentSession();
                sessions[key] = session;
            }

            session.Busy = true;
        }

        try
        {
            if (session.Connection is null)
            {
                await Open(session, key, agent, folder, cancellationToken);
            }

            return await Ask(session, key, agent, job, output, cancellationToken);
        }
        catch (AcpFailedException failed)
        {
            Discard(key, session);
            return Error(failed.Message);
        }
        catch (AcpErrorException error)
        {
            Discard(key, session);
            return Error(error.Message);
        }
        catch (ConnectorRefusedException refusal)
        {
            Discard(key, session);
            return Error(refusal.Message);
        }
        catch (OperationCanceledException)
        {
            Discard(key, session);
            throw;
        }
        finally
        {
            Rest(key, session);
        }
    }

    /// <summary>Stops every agent process: the connector is stopping.</summary>
    public async ValueTask DisposeAsync()
    {
        List<AgentSession> all;

        lock (gate)
        {
            stopped = true;
            all = [.. sessions.Values];
            sessions.Clear();
        }

        foreach (var session in all)
        {
            session.Idle?.Dispose();

            if (session.Connection is { } connection)
            {
                await connection.DisposeAsync();
            }
        }
    }

    #endregion

    #region Private Methods

    private async Task Open(
        AgentSession session,
        (string Agent, string Conversation, string Folder) key,
        AgentCommand agent,
        string folder,
        CancellationToken cancellationToken)
    {
        var connection = new AcpConnection(start(agent, folder), logger)
        {
            Notified = (method, parameters) => method == "session/update" && session.Update is { } update ? update(parameters) : Task.CompletedTask,
            Requested = (method, parameters) => method == "session/request_permission" ? Permission(session, parameters) : Task.FromResult<object?>(null),
        };
        session.Connection = connection;

        var initialized = await connection.Request(
            "initialize",
            new
            {
                protocolVersion = ProtocolVersion,
                clientCapabilities = new { fs = new { readTextFile = false, writeTextFile = false }, terminal = false },
                clientInfo = new { name = "drover-connector", version = typeof(AcpAgents).Assembly.GetName().Version?.ToString(3) },
            },
            cancellationToken);
        var version = initialized.ValueKind is JsonValueKind.Object && initialized.TryGetProperty("protocolVersion", out var value) ? value : default;

        if (version.ValueKind is not JsonValueKind.Number || !version.TryGetInt32(out var number) || number != ProtocolVersion)
        {
            throw new AcpFailedException(VersionSentence(version.ValueKind is JsonValueKind.Undefined ? "unknown" : version.ToString()));
        }

        if (CanLoad(initialized) && remembered.Find(key) is { } earlier && await Load(connection, earlier, folder, cancellationToken))
        {
            session.Id = earlier;
            return;
        }

        JsonElement created;

        try
        {
            created = await connection.Request("session/new", new { cwd = folder, mcpServers = Array.Empty<object>() }, cancellationToken);
        }
        catch (AcpErrorException error) when (error.Code == AuthRequired)
        {
            throw new AcpFailedException(SignInSentence);
        }

        session.Id = created.ValueKind is JsonValueKind.Object
            && created.TryGetProperty("sessionId", out var id)
            && id.ValueKind is JsonValueKind.String
                ? id.GetString()
                : throw new AcpFailedException(AcpConnection.InvalidSentence);
        remembered.Remember(key, session.Id!);
    }

    private static bool CanLoad(JsonElement initialized) =>
        initialized.TryGetProperty("agentCapabilities", out var capabilities)
        && capabilities.ValueKind is JsonValueKind.Object
        && capabilities.TryGetProperty("loadSession", out var load)
        && load.ValueKind is JsonValueKind.True;

    /// <summary>
    /// Asks the agent to load a session it had before. What it replays of the old conversation is dropped: nothing
    /// listens for updates until a prompt is sent. An agent that no longer has the session starts a new one.
    /// </summary>
    private async Task<bool> Load(AcpConnection connection, string id, string folder, CancellationToken cancellationToken)
    {
        try
        {
            await connection.Request("session/load", new { sessionId = id, cwd = folder, mcpServers = Array.Empty<object>() }, cancellationToken);
            return true;
        }
        catch (AcpErrorException error) when (error.Code == AuthRequired)
        {
            throw new AcpFailedException(SignInSentence);
        }
        catch (AcpErrorException gone)
        {
            logger.LogInformation(gone, "An agent could not load its earlier session, so it starts a new one.");
            return false;
        }
    }

    private async Task<LocalJobOutcome> Ask(
        AgentSession session,
        (string, string, string) key,
        AgentCommand agent,
        LocalAgentJob job,
        Func<string, string, Task> output,
        CancellationToken cancellationToken)
    {
        var message = new StringBuilder();
        session.Output = output;
        session.Update = parameters => Update(session, parameters, message, output);

        using var limit = job.TimeoutSeconds is > 0 and < int.MaxValue
            ? new CancellationTokenSource(TimeSpan.FromSeconds(job.TimeoutSeconds), time)
            : new CancellationTokenSource();
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, limit.Token);
        var prompting = session.Connection!.Request(
            "session/prompt",
            new { sessionId = session.Id, prompt = new[] { new { type = "text", text = job.Prompt } } },
            CancellationToken.None);

        var stopped = Task.Delay(Timeout.InfiniteTimeSpan, time, stop.Token);

        if (await Task.WhenAny(prompting, stopped) != prompting)
        {
            await Cancel(session, prompting);
            remembered.Forget(key);
            Discard(key, session);
            cancellationToken.ThrowIfCancellationRequested();
            return Error(new LocalAgentResult(agent.Name, "cancelled", message.ToString(), TimedOutSentence));
        }

        var answer = await prompting;
        var reason = answer.ValueKind is JsonValueKind.Object
            && answer.TryGetProperty("stopReason", out var said)
            && said.ValueKind is JsonValueKind.String
                ? said.GetString()!
                : throw new AcpFailedException(AcpConnection.InvalidSentence);

        if (reason == "cancelled")
        {
            remembered.Forget(key);
            Discard(key, session);
        }

        return reason == "refusal"
            ? Error(new LocalAgentResult(agent.Name, reason, message.ToString(), RefusalSentence))
            : new LocalJobOutcome(JsonSerializer.SerializeToElement(new LocalAgentResult(agent.Name, reason, message.ToString())), false);
    }

    /// <summary>
    /// Tells the agent to stop, answers every permission request after it with <c>cancelled</c>, and waits
    /// <see cref="CancelGrace"/> for its last answer before the process is stopped.
    /// </summary>
    private async Task Cancel(AgentSession session, Task<JsonElement> prompting)
    {
        session.Cancelling = true;

        var notifying = session.Connection!.Notify("session/cancel", new { sessionId = session.Id }, CancellationToken.None);
        await notifying.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);

        if (notifying.IsCompletedSuccessfully)
        {
            await ((Task)prompting).WaitAsync(CancelGrace, time).ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
        }
    }

    private static async Task Update(AgentSession session, JsonElement parameters, StringBuilder message, Func<string, string, Task> output)
    {
        if (parameters.ValueKind is not JsonValueKind.Object
            || !parameters.TryGetProperty("update", out var update)
            || update.ValueKind is not JsonValueKind.Object)
        {
            return;
        }

        switch (Text(update, "sessionUpdate"))
        {
            case "agent_message_chunk":
                if (update.TryGetProperty("content", out var content) && Text(content, "type") == "text" && Text(content, "text") is { } text)
                {
                    message.Append(text);
                    await output("message", text);
                }

                break;
            case "tool_call" or "tool_call_update":
                var id = Text(update, "toolCallId") ?? string.Empty;
                var known = session.Calls.GetValueOrDefault(id);
                var call = new ToolCallSeen(
                    Text(update, "status") ?? known?.Status ?? "pending",
                    Text(update, "kind") ?? known?.Kind ?? "other",
                    Text(update, "title") ?? known?.Title ?? id);
                session.Calls[id] = call;
                await output("activity", $"{call.Status}, {call.Kind}: {call.Title}\n");
                break;
            default:
                // Thoughts, plans and the rest stay on this computer.
                break;
        }
    }

    private static async Task<object?> Permission(AgentSession session, JsonElement parameters)
    {
        if (session.Cancelling)
        {
            return Cancelled;
        }

        var title = parameters.ValueKind is JsonValueKind.Object && parameters.TryGetProperty("toolCall", out var call)
            ? Text(call, "title") ?? Text(call, "toolCallId")
            : null;
        List<JsonElement> options = parameters.ValueKind is JsonValueKind.Object
            && parameters.TryGetProperty("options", out var list)
            && list.ValueKind is JsonValueKind.Array
                ? [.. list.EnumerateArray()]
                : [];
        var once = options.FirstOrDefault(option => Text(option, "kind") == "allow_once");
        var output = session.Output ?? ((_, _) => Task.CompletedTask);

        if (Text(once, "optionId") is { } allow)
        {
            await output("activity", $"Allowed once: {title ?? "a step"}\n");
            return new { outcome = new { outcome = "selected", optionId = allow } };
        }

        await output("activity", "Refused: no one-time option\n");
        var reject = options.FirstOrDefault(option => Text(option, "kind") == "reject_once");
        return Text(reject, "optionId") is { } refuse
            ? new { outcome = new { outcome = "selected", optionId = refuse } }
            : Cancelled;
    }

    /// <summary>Marks the session free again and closes it after <see cref="IdleAfter"/> unless another prompt comes.</summary>
    private void Rest((string, string, string) key, AgentSession session)
    {
        lock (gate)
        {
            session.Busy = false;
            session.Cancelling = false;
            session.Update = null;
            session.Output = null;

            if (!sessions.TryGetValue(key, out var current) || current != session)
            {
                return;
            }

            session.Idle = time.CreateTimer(_ => CloseIdle(key, session), null, IdleAfter, Timeout.InfiniteTimeSpan);
        }
    }

    private void CloseIdle((string, string, string) key, AgentSession session)
    {
        lock (gate)
        {
            if (session.Busy || !sessions.TryGetValue(key, out var current) || current != session)
            {
                return;
            }
        }

        Discard(key, session);
    }

    /// <summary>Forgets the session and stops its process and everything it started.</summary>
    private void Discard((string, string, string) key, AgentSession session)
    {
        lock (gate)
        {
            if (sessions.TryGetValue(key, out var current) && current == session)
            {
                sessions.Remove(key);
            }
        }

        session.Idle?.Dispose();
        session.Connection?.Stop();
    }

    private static object Cancelled => new { outcome = new { outcome = "cancelled" } };

    private static string? Text(JsonElement element, string name) =>
        element.ValueKind is JsonValueKind.Object
        && element.TryGetProperty(name, out var value)
        && value.ValueKind is JsonValueKind.String
            ? value.GetString()
            : null;

    private static LocalJobOutcome Error(string sentence) => new(JsonSerializer.SerializeToElement(new LocalJobError(sentence)), true);

    private static LocalJobOutcome Error(LocalAgentResult result) => new(JsonSerializer.SerializeToElement(result), true);

    #endregion

    #region Nested Types

    private sealed record ToolCallSeen(string Status, string Kind, string Title);

    private sealed class AgentSession
    {
        #region Properties

        public AcpConnection? Connection { get; set; }

        public string? Id { get; set; }

        public bool Busy { get; set; }

        public bool Cancelling { get; set; }

        public ITimer? Idle { get; set; }

        public Func<JsonElement, Task>? Update { get; set; }

        public Func<string, string, Task>? Output { get; set; }

        public Dictionary<string, ToolCallSeen> Calls { get; } = [];

        #endregion
    }

    #endregion
}
