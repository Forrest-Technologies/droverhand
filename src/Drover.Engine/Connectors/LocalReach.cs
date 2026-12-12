namespace Drover.Engine.Connectors;

/// <summary>Why a run's tree may or may not use its person's own computers, from how its root run started.</summary>
public enum LocalRootKind
{
    /// <summary>The root run came from the person's own message: the tools are offered, and the first call asks.</summary>
    Attended,

    /// <summary>
    /// The root run is a time routine of the run's own person. Only a computer that lets routines use it, and on
    /// which the person already approved the root bot, is offered; no call waits for a card.
    /// </summary>
    Routine,

    /// <summary>An initiative, a call routine, a routine another person ran once, or anything else: never offered.</summary>
    Never,
}


/// <summary>One of the person's computers a run's tree may use, and whether it is connected now.</summary>
public sealed record LocalComputer(Connector Connector, bool Connected);


/// <summary>
/// What a run's tree may do on its person's own computers, read in one tenant scope as that person. Row-level
/// security returns that person's own connectors only, so another member's computer is never in it.
/// </summary>
public sealed record LocalReach(
    LocalRootKind Kind,
    Guid RootRunId,
    Guid RootThreadId,
    Guid RootBotId,
    bool Shared,
    IReadOnlyList<LocalComputer> Paired,
    IReadOnlyList<LocalComputer> Usable,
    IReadOnlyList<LocalComputer> Unchosen,
    IReadOnlyList<Connector> Browsers)
{
    #region Constants

    public const string NeverSentence =
        "Bots can use your own computers only in a conversation you started with your own message.";

    public const string RoutineSentence =
        "This routine may not use that computer: it lets routines use it only for a bot the person already approved there, with \"Let routines use this computer\" on.";

    public const string SharedSentence =
        "This conversation is shared, and none of your computers allows shared conversations.";

    public const string NoComputerSentence = "You have no paired computer in this space.";

    public const string UnchosenSentence =
        "Your computers let only the bots you chose use them, and this bot is not one of them. You can choose it on the Computers screen.";

    #endregion

    #region Public Methods

    /// <summary>
    /// Reads the reach of <paramref name="runId"/>'s tree for the current tenant's person. Must run inside a tenant
    /// scope. <paramref name="connectedClaims"/> says whether a connector holds an open claim now. A computer that lets
    /// only chosen bots use it is usable only by the run's own bot when it is one of them; a bot it hands work to is
    /// judged by itself, never by the bot that asked it.
    /// </summary>
    public static async Task<LocalReach> Read(
        IServiceProvider services,
        Guid runId,
        Func<Guid, bool> connectedClaims,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        var runs = services.GetRequiredService<RunRepository>();
        var run = await runs.FindRun(runId, cancellationToken)
            ?? throw new BuiltinToolException("This run no longer exists.");
        var root = run.RootRunId == run.Id ? run : await runs.FindRun(run.RootRunId, cancellationToken) ?? run;
        var thread = await services.GetRequiredService<ThreadRepository>().FindThread(root.ThreadId, cancellationToken);
        var shared = thread is null || thread.AudienceUserId != root.PrincipalUserId;
        var kind = await KindOf(services, root, cancellationToken);
        var connectors = services.GetRequiredService<ConnectorRepository>();
        var access = await connectors.ListAccess(run.BotId, cancellationToken);
        List<LocalComputer> paired = [];
        List<LocalComputer> usable = [];
        List<LocalComputer> unchosen = [];
        List<Connector> browsers = [];

        foreach (var (connector, allowed) in access)
        {
            var computer = new LocalComputer(connector, IsConnected(connector, connectedClaims, now));
            if (connector.Platform == Connector.BrowserPlatform)
            {
                if (allowed && computer.Connected && kind is LocalRootKind.Attended && !shared
                    && root.PrincipalUserId == run.PrincipalUserId && root.Id == run.RootRunId)
                {
                    browsers.Add(connector);
                }

                continue;
            }

            paired.Add(computer);

            if (!await IsUsable(connectors, computer.Connector, kind, shared, root.BotId, cancellationToken))
            {
                continue;
            }

            if (!allowed)
            {
                unchosen.Add(computer);
            }
            else
            {
                usable.Add(computer);
            }
        }

        return new LocalReach(kind, root.Id, root.ThreadId, root.BotId, shared, paired, usable, unchosen, browsers);
    }

    public static bool IsConnected(Connector connector, Func<Guid, bool> connectedClaims, DateTimeOffset now) =>
        (connector.Platform != Connector.BrowserPlatform || connector.LastSeenAt is not null)
        && (connectedClaims(connector.Id)
            || (connector.LastSeenAt is { } seen && now - seen < ConnectorService.ConnectedWindow));

    /// <summary>
    /// The computer a call means: the one it names, or the only usable one, or the only connected one. Throws the
    /// sentence the model is given when none or several fit.
    /// </summary>
    public LocalComputer Pick(string? name) =>
        Find(name) is { Computer: { } computer } ? computer : throw new BuiltinToolException(Find(name).Refusal!);

    /// <summary>The computer a call means, or the sentence that says why none fits.</summary>
    public (LocalComputer? Computer, string? Refusal) Find(string? name)
    {
        if (Usable.Count == 0)
        {
            return (null, WhyNone());
        }

        if (!string.IsNullOrWhiteSpace(name))
        {
            var named = Usable.FirstOrDefault(computer => IsNamed(computer, name));
            return named is not null ? (named, null)
                : Unchosen.Any(computer => IsNamed(computer, name)) ? (null, UnchosenNamedSentence(name.Trim()))
                : (null, $"No computer named {name.Trim()} can be used here. Use one of: {Names()}.");
        }

        if (Usable.Count == 1)
        {
            return (Usable[0], null);
        }

        var connected = Usable.Where(computer => computer.Connected).ToList();
        return connected.Count == 1
            ? (connected[0], null)
            : (null, $"More than one computer can be used here. Name one in computer: {Names()}.");
    }

    /// <summary>What the model is told when it names a computer that does not let this bot use it.</summary>
    public static string UnchosenNamedSentence(string computerName) =>
        $"{computerName} lets only the bots its person chose use it, and this bot is not one of them.";

    /// <summary>Why no computer may be used, in one sentence.</summary>
    public string WhyNone() =>
        Kind switch
        {
            LocalRootKind.Never => NeverSentence,
            _ when Paired.Count == 0 => NoComputerSentence,
            _ when Unchosen.Count > 0 => UnchosenSentence,
            LocalRootKind.Routine => RoutineSentence,
            _ when Shared => SharedSentence,
            _ => NoComputerSentence,
        };

    #endregion

    #region Private Methods

    private string Names() => string.Join(", ", Usable.Select(computer => computer.Connector.Name));

    private static bool IsNamed(LocalComputer computer, string name) =>
        string.Equals(computer.Connector.Name, name.Trim(), StringComparison.OrdinalIgnoreCase);

    /// <summary>
    /// A message from the person is attended. A time routine counts only when the person it runs for owns it: "Run
    /// once now" by anyone else runs another person's prompt. A call routine and an initiative never count.
    /// </summary>
    private static async Task<LocalRootKind> KindOf(IServiceProvider services, Run root, CancellationToken cancellationToken)
    {
        if (root.Trigger is RunTrigger.Message)
        {
            return LocalRootKind.Attended;
        }

        if (root.Trigger is not RunTrigger.Schedule || root.TriggerMessageId is not { } messageId)
        {
            return LocalRootKind.Never;
        }

        var scheduleId = await services.GetRequiredService<MessageRepository>().FindScheduleId(messageId, cancellationToken);
        var schedule = scheduleId is { } id
            ? await services.GetRequiredService<BotScheduleRepository>().FindSchedule(root.BotId, id, cancellationToken)
            : null;
        return schedule is { Trigger: ScheduleTrigger.Time } && schedule.OwnerUserId == root.PrincipalUserId
            ? LocalRootKind.Routine
            : LocalRootKind.Never;
    }

    private static async Task<bool> IsUsable(
        ConnectorRepository connectors,
        Connector connector,
        LocalRootKind kind,
        bool shared,
        Guid rootBotId,
        CancellationToken cancellationToken) =>
        kind switch
        {
            LocalRootKind.Never => false,
            _ when shared && !connector.AllowShared => false,
            LocalRootKind.Routine => connector.AllowRoutines && await connectors.HasFolderApprovalForBot(connector.Id, rootBotId, cancellationToken),
            _ => true,
        };

    #endregion
}
