namespace Drover.Engine.Connectors;

/// <summary>
/// What the four <c>local.*</c> tools do on the server: find the computer a call means, decide whether it waits for
/// its person's approval in this conversation, and hand the job to <see cref="ConnectorBroker"/>. No tenant scope is
/// open while a job waits. The connector checks folders, sizes and its own two switches again on the computer.
/// </summary>
public sealed class LocalComputers(
    ConnectorBroker broker,
    ConnectorHub hub,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time)
{
    #region Constants

    public const string TooLarge = "That file is larger than one mebibyte, so it cannot be read or written this way.";

    public const string SharedConsentSentence =
        "Other people here can write things the bot reads, and see what it does on this computer.";

    #endregion

    #region Public Methods

    /// <summary>What the card says approving lets the bots do.</summary>
    public static string ConsentSentence(string botName, string computerName) =>
        $"{botName} and the bots it hands work to want to work on {computerName} for this conversation. They can run programs as you, in any folder, and what they read there can steer them.";

    /// <summary>
    /// True when the call waits for its person: no approval of this computer for the root bot in the root
    /// conversation, or one given while the conversation was private that is now shared. A routine run never waits.
    /// </summary>
    public async Task<bool> RequiresApproval(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowLocalConnectors)
        {
            return true;
        }

        var reach = await Reach(call, cancellationToken);

        if (reach.Kind is LocalRootKind.Routine)
        {
            return false;
        }

        if (TryPick(reach, call) is not { } computer)
        {
            return true;
        }

        var approval = await call.Tenant.Transact(
            services => services.GetRequiredService<ConnectorRepository>()
                .FindApproval(computer.Connector.Id, reach.RootThreadId, reach.RootBotId, cancellationToken),
            cancellationToken);
        return approval is null || (reach.Shared && !approval.ApprovedShared);
    }

    /// <summary>
    /// Why a held call is refused with no card: the server turned the tools off, the run may not use a computer, the
    /// call names none it may use, the computer is not connected, or a routine would have to wait.
    /// </summary>
    public async Task<string?> RefuseBeforeAsking(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowLocalConnectors)
        {
            return ConnectorService.TurnedOff;
        }

        var reach = await Reach(call, cancellationToken);

        if (reach.Kind is LocalRootKind.Never)
        {
            return LocalReach.NeverSentence;
        }

        if (reach.Kind is LocalRootKind.Routine)
        {
            return LocalReach.RoutineSentence;
        }

        var (computer, refusal) = reach.Find(ComputerName(call.Arguments));
        return computer is null
            ? refusal
            : computer.Connected ? null : ConnectorBroker.NotConnectedSentence(computer.Connector.Name);
    }

    /// <summary>
    /// Binds the computer the person approves into the call's arguments, so the answer approves that computer and no
    /// other, and says what the approval lets the bots do.
    /// </summary>
    public async Task<ToolApprovalPreparation> PrepareApproval(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var reach = await Reach(call, cancellationToken);
        var computer = reach.Pick(ComputerName(call.Arguments));
        var botName = await call.Tenant.Transact(
            async services => (await services.GetRequiredService<BotRepository>().FindBot(reach.RootBotId, cancellationToken))?.Name ?? "This bot",
            cancellationToken);
        var arguments = JsonNode.Parse(call.Arguments.GetRawText()) as JsonObject ?? [];
        arguments["computer"] = computer.Connector.Name;
        var consent = ConsentSentence(botName, computer.Connector.Name);

        if (reach.Shared)
        {
            consent = $"{consent} {SharedConsentSentence}";
        }

        return new ToolApprovalPreparation(
            JsonSerializer.SerializeToElement(arguments),
            [
                new ToolApprovalDetail(ToolApprovalRequested.ComputerDetail, computer.Connector.Name),
                new ToolApprovalDetail(ToolApprovalRequested.ConsentDetail, consent),
            ]);
    }

    public async Task<JsonElement> RunCommand(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var computer = await Choose(call, cancellationToken);
        var command = Required(call.Arguments, "command");

        if (command.Length > ConnectorLimits.MaxCommandCharacters)
        {
            throw new BuiltinToolException($"The command is longer than {ConnectorLimits.MaxCommandCharacters} characters.");
        }

        var request = JsonSerializer.SerializeToElement(new LocalRunJob(command, Optional(call.Arguments, "folder"), TimeoutSeconds(call.Arguments)));
        var stdout = new StringBuilder();
        var stderr = new StringBuilder();
        var outcome = await Job(
            call,
            computer,
            ConnectorJobKind.Run,
            request,
            chunk => (chunk.Stream == ToolOutputChunk.Stderr ? stderr : stdout).Append(chunk.Text),
            cancellationToken);

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = outcome.Result.Deserialize<LocalRunResult>();
        return LocalTools.Result(new
        {
            computer = computer.Name,
            exit_code = result?.ExitStatus,
            stdout = stdout.ToString(),
            stderr = stderr.ToString(),
            platform = result?.Platform ?? computer.Platform,
            truncated = outcome.Truncated ? true : (bool?)null,
            error = result is { TimedOut: true } ? "The command did not finish within its time limit, so it and everything it started were stopped." : null,
        });
    }

    public async Task<JsonElement> ReadFile(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var computer = await Choose(call, cancellationToken);
        var path = Path(call.Arguments, required: true);
        var outcome = await Job(call, computer, ConnectorJobKind.ReadFile, JsonSerializer.SerializeToElement(new LocalPathJob(path)), null, cancellationToken);

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = outcome.Result.Deserialize<LocalReadFileResult>()
            ?? throw new BuiltinToolException("The computer answered with something that is not a file.");

        if (result.Size > ConnectorLimits.MaxFileBytes
            || (result.Content is { } content && Encoding.UTF8.GetByteCount(content) > ConnectorLimits.MaxFileBytes))
        {
            throw new BuiltinToolException(TooLarge);
        }

        return LocalTools.Result(new
        {
            computer = computer.Name,
            path = result.Path,
            content = result.Content,
            size = result.Size,
            binary = result.Binary ? true : (bool?)null,
        });
    }

    public async Task<JsonElement> WriteFile(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var path = Path(call.Arguments, required: true);
        var content = Required(call.Arguments, "content", allowEmpty: true);

        if (Encoding.UTF8.GetByteCount(content) > ConnectorLimits.MaxFileBytes)
        {
            throw new BuiltinToolException(TooLarge);
        }

        var computer = await Choose(call, cancellationToken);
        var outcome = await Job(call, computer, ConnectorJobKind.WriteFile, JsonSerializer.SerializeToElement(new LocalWriteFileJob(path!, content)), null, cancellationToken);

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = outcome.Result.Deserialize<LocalWriteFileResult>();
        return LocalTools.Result(new { computer = computer.Name, path = result?.Path ?? path, bytes = result?.Bytes });
    }

    public async Task<JsonElement> ListFiles(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var computer = await Choose(call, cancellationToken);
        var outcome = await Job(call, computer, ConnectorJobKind.ListFiles, JsonSerializer.SerializeToElement(new LocalPathJob(Path(call.Arguments, required: false))), null, cancellationToken);

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = outcome.Result.Deserialize<LocalListFilesResult>()
            ?? throw new BuiltinToolException("The computer answered with something that is not a folder.");
        return LocalTools.Result(new
        {
            computer = computer.Name,
            path = result.Path,
            entries = result.Entries.Take(ConnectorLimits.MaxListEntries).Select(entry => new { name = entry.Name, kind = entry.Kind, size = entry.Size }),
            truncated = result.Truncated || result.Entries.Count > ConnectorLimits.MaxListEntries ? true : (bool?)null,
        });
    }

    /// <summary>The seconds a command may run: 60 unless asked, never more than the deployment allows. No limit cuts nothing.</summary>
    public int TimeoutSeconds(JsonElement arguments)
    {
        var asked = arguments.ValueKind is JsonValueKind.Object
            && arguments.TryGetProperty("timeout_seconds", out var value)
            && value.ValueKind is JsonValueKind.Number
            && value.TryGetInt32(out var seconds)
            && seconds > 0
                ? seconds
                : LocalTools.DefaultCommandSeconds;
        return Math.Min(asked, deployment.Value.Rules.MaxSandboxCommandSeconds);
    }

    #endregion

    #region Private Methods

    private Task<LocalReach> Reach(BuiltinToolCall call, CancellationToken cancellationToken) =>
        call.Tenant.Transact(
            services => LocalReach.Read(services, call.RunId, hub.HasOpenClaim, time.GetUtcNow(), cancellationToken),
            cancellationToken);

    private static LocalComputer? TryPick(LocalReach reach, BuiltinToolCall call) => reach.Find(ComputerName(call.Arguments)).Computer;

    /// <summary>
    /// The computer the call runs on, read again when it runs: the server may have turned the tools off, or a routine's
    /// computer may no longer let routines use it, since the call was offered.
    /// </summary>
    private async Task<Connector> Choose(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowLocalConnectors)
        {
            throw new BuiltinToolException(ConnectorService.TurnedOff);
        }

        var reach = await Reach(call, cancellationToken);
        var computer = reach.Pick(ComputerName(call.Arguments)).Connector;

        // The computer picked now must be one its person allowed in this conversation: another computer may have
        // connected since the call was held, and a card whose computer could not be read approved none.
        if (reach.Kind is not LocalRootKind.Routine)
        {
            var approval = await call.Tenant.Transact(
                services => services.GetRequiredService<ConnectorRepository>()
                    .FindApproval(computer.Id, reach.RootThreadId, reach.RootBotId, cancellationToken),
                cancellationToken);

            if (approval is null || (reach.Shared && !approval.ApprovedShared))
            {
                throw new BuiltinToolException(
                    $"{computer.Name} was not allowed in this conversation. Name the computer its person allowed, or ask again.");
            }
        }

        return computer;
    }

    /// <summary>
    /// Runs one job and marks the run tainted by its output and its result: both come from the person's machine.
    /// </summary>
    private async Task<ConnectorJobOutcome> Job(
        BuiltinToolCall call,
        Connector computer,
        ConnectorJobKind kind,
        JsonElement request,
        Action<ToolOutputChunk>? collect,
        CancellationToken cancellationToken)
    {
        var tainted = 0;

        async Task TaintOnce()
        {
            if (Interlocked.Exchange(ref tainted, 1) == 0)
            {
                await call.Taint();
            }
        }

        var watched = call with
        {
            Output = async chunk =>
            {
                collect?.Invoke(chunk);
                await TaintOnce();
                await call.Output(chunk);
            },
        };
        var outcome = await broker.RunJob(watched, computer.Id, kind, request, cancellationToken);
        await TaintOnce();
        return outcome;
    }

    private static JsonElement Failed(Connector computer, ConnectorJobOutcome outcome) =>
        LocalTools.Result(new
        {
            computer = computer.Name,
            error = outcome.Result.ValueKind is JsonValueKind.Object
                && outcome.Result.TryGetProperty("error", out var error)
                && error.ValueKind is JsonValueKind.String
                    ? error.GetString()
                    : "The computer could not do that.",
        });

    private static string? ComputerName(JsonElement arguments) => Optional(arguments, "computer");

    private static string? Path(JsonElement arguments, bool required)
    {
        var path = required ? Required(arguments, "path") : Optional(arguments, "path");

        return path is { Length: > ConnectorLimits.MaxPathCharacters }
            ? throw new BuiltinToolException($"The path is longer than {ConnectorLimits.MaxPathCharacters} characters.")
            : path;
    }

    private static string Required(JsonElement arguments, string name, bool allowEmpty = false) =>
        Optional(arguments, name, allowEmpty) ?? throw new BuiltinToolException($"The argument {name} is required and must be text.");

    private static string? Optional(JsonElement arguments, string name, bool allowEmpty = false) =>
        arguments.ValueKind is JsonValueKind.Object
        && arguments.TryGetProperty(name, out var value)
        && value.ValueKind is JsonValueKind.String
        && value.GetString() is { } text
        && (allowEmpty || !string.IsNullOrWhiteSpace(text))
            ? text
            : null;

    #endregion
}
