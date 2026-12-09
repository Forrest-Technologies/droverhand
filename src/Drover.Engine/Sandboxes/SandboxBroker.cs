namespace Drover.Engine.Sandboxes;

/// <summary>What a command left behind: its exit code (none when it was stopped), and its output as the model reads it.</summary>
public sealed record SandboxCommandResult(int? ExitCode, string Stdout, string Stderr, bool Truncated, bool TimedOut, bool NewSandbox);

/// <summary>A file read from a sandbox. <see cref="Content"/> is null when the bytes are not UTF-8 text.</summary>
public sealed record SandboxFileResult(string? Content, long Size, bool NewSandbox);

/// <summary>The entries of a folder in a sandbox, at most a fixed number of them.</summary>
public sealed record SandboxListResult(IReadOnlyList<SandboxEntry> Entries, bool Truncated, bool NewSandbox);

/// <summary>A screenshot of a sandbox's screen, as a PNG file, and the size it says it is.</summary>
public sealed record SandboxScreenshot(byte[] Png, int Width, int Height, bool NewSandbox);


/// <summary>How an attempt to let go of a held mouse button on a sandbox's screen ended.</summary>
public enum ReleaseOutcome
{
    /// <summary>The button was let go of.</summary>
    Released,

    /// <summary>The sandbox is out of use or destroyed, so no button on it can be held by anything that
    /// matters.</summary>
    Gone,

    /// <summary>
    /// The sandbox could not be reached to let go: its row says it is paused or expired, or has no token.
    /// </summary>
    Unreachable,
}


/// <summary>
/// Who is using a bot's sandbox: a run's work (<see cref="OfARun"/>), which is the bot itself in a tool call
/// (<see cref="Call"/> is set) or the copy of a file attached to the run's conversation, or a person acting on the
/// bot's own sandbox from the sandbox screen. <see cref="Tenant"/> opens the short transactions as the run's person
/// or as the person acting. Only direct sandbox controls may set <see cref="ClearsPause"/>.
/// </summary>
public sealed record SandboxCaller(
    RunTenant Tenant,
    Guid BotId,
    BuiltinToolCall? Call = null,
    bool OfARun = false,
    bool ClearsPause = false)
{
    public static SandboxCaller Of(BuiltinToolCall call) => new(call.Tenant, call.BotId, call, OfARun: true);
}


/// <summary>
/// The only caller of <see cref="ISandboxProvider"/>, for a bot's tool calls and for a person acting on a bot's own
/// sandbox alike, so the same limits bind both. For each sandbox tool call it works out which sandbox the bot
/// means and whether it may use it, finds or creates that sandbox's row and token in one short tenant transaction,
/// then calls the provider with no transaction open, and records the use in another short one. The access token goes
/// from the vault into the handle and nowhere else: output is scrubbed of it before it reaches an event or a result,
/// and no log, exception, or argument carries it.
/// </summary>
public sealed class SandboxBroker(
    ISandboxProvider provider,
    SandboxAvailability availability,
    IOptions<DeploymentPolicyOptions> deployment,
    IOptions<RunOptions> runOptions,
    SandboxCommandLocks commandLocks,
    RunScopes scopes,
    GitHostAccess git,
    TimeProvider time,
    ILogger<SandboxBroker> logger,
    IEgressTokens? egress = null)
{
    #region Private Fields

    /// <summary>How long a sandbox stays up past a command's own limit, so it cannot pause under a running command.</summary>
    private static readonly TimeSpan commandMargin = TimeSpan.FromMinutes(1);

    private const int DefaultCommandSeconds = 60;

    private static readonly TimeSpan defaultIdle = TimeSpan.FromMinutes(15);

    private static readonly TimeSpan extensionWindow = TimeSpan.FromSeconds(10);

    private readonly SandboxMemo<Extension> extensions = new(time, extensionWindow);

    private readonly SandboxMemo<bool> displays = new(time, TimeSpan.FromSeconds(30));

    /// <summary>
    /// Sandboxes whose screen was started, or tried, since they last came up, so a use that is not a screen action
    /// starts it once and not on every command. Forgotten with the other memos whenever the sandbox may have lost its
    /// programs: a pause, a resume from a pause, a restart, a change of network rules, or a provider that says it is
    /// not running.
    /// </summary>
    private readonly SandboxMemo<bool> screensStarted = new(time, TimeSpan.FromDays(1));

    private const string HeldSentence =
        "A person has this sandbox's screen right now, because a bot that shares it asked them to take it over. Nothing was done in the sandbox. Try again once they hand it back; an owner or admin can see who holds it, and stop that run, on the bot's sandbox page.";

    private const string MovedSentence =
        "The bot's sandbox changed while this was under way, so nothing was done. Try again.";

    private const string PausedByPersonSentence =
        "A person paused this sandbox, so nothing was done in it. It stays paused until an owner or admin of this space starts it on the bot's sandbox page.";

    private const string CutOffByPauseSentence =
        "A person paused this sandbox while this command was running, so it was cut off. It stays paused until an owner or admin of this space starts it on the bot's sandbox page.";

    private const string ResetOvertakenSentence =
        "The sandbox changed while it was being reset, so nothing was replaced. Try again.";

    private const string ResetUnchangedSentence = "The sandbox this bot has was not changed.";

    private const string OneSizeSentence = "This server's sandbox image comes in one size. In the bot's Sandbox settings, set Size to Default.";

    private const string ResetAtQuotaSentence = "To start fresh anyway, turn it off and then start it.";

    private const string HeldForBotWhat =
        "A mouse button a person pressed on this sandbox's screen could not be let go of, so nothing was done.";

    private const string HeldForBotNext =
        "Try again in a moment; an owner or admin can let go of it or rebuild the sandbox from the bot's sandbox page.";

    private const string HeldForBotSentence = $"{HeldForBotWhat} {HeldForBotNext}";

    private const string ClosedConversationSentence =
        "This conversation is private, and others in this space can reach this bot's sandbox, so it was not changed.";

    private const int MaxEntries = 1000;

    /// <summary>The least time a sandbox stays up for a desktop action: starting the display can take a minute and a half.</summary>
    private static readonly TimeSpan desktopMargin = TimeSpan.FromMinutes(2);

    /// <summary>
    /// The longest a use that ended waits to give its longer time back. It runs after the caller may have been
    /// cancelled, so it carries no token of the caller's, and a provider that hangs must not hold the request.
    /// </summary>
    private static readonly TimeSpan giveBackBound = TimeSpan.FromSeconds(5);

    private SandboxPointerHolds? holds;

    #endregion

    #region Properties

    /// <summary>The folder, under the sandbox's home folder, where a screenshot the screen reader could not describe is kept.</summary>
    public const string ScreenshotFolder = "screenshots";

    /// <summary>
    /// Runs after a bot write has passed its audience check and before the sandbox is acquired. A test holds the
    /// write open here so a narrowing can commit in between. Production leaves it unset.
    /// </summary>
    public Func<CancellationToken, Task>? BeforeAcquire { get; set; }

    /// <summary>
    /// Runs when a person's screen action has found its sandbox and is about to wait for the sandbox's command lock. A
    /// test uses it to know the action has its sandbox before it waits. Not used outside tests.
    /// </summary>
    internal Action? LeaseHeld { get; set; }

    /// <summary>
    /// Runs as a person's pause, rebuild or turn off begins to look for the sandbox it acts on, inside the screen's
    /// gate, so a test can end the request during that lookup. Not used outside tests.
    /// </summary>
    internal Func<CancellationToken, Task>? BeforePowerLookup { get; set; }

    /// <summary>
    /// Runs in a power control's lookup right after the caller's role was read and before the bot's sharing group and
    /// sandbox are, so a test can change them in between. Not used outside tests.
    /// </summary>
    internal Func<CancellationToken, Task>? AfterPowerAuthorized { get; set; }

    /// <summary>
    /// Runs in a rebuild once its sandbox is checked and before it is taken out of use, so a test can take it out of
    /// use first. Not used outside tests.
    /// </summary>
    internal Func<CancellationToken, Task>? BeforeRetire { get; set; }

    /// <summary>
    /// Runs in a rebuild after the old sandbox is taken out of use and before the new one is looked for, so a test can
    /// change the sharing group or make a row in between. Not used outside tests.
    /// </summary>
    internal Func<CancellationToken, Task>? BeforeRebuildCreate { get; set; }

    /// <summary>
    /// The mouse buttons people hold down on each physical sandbox's screen, and the gate every person's input, every
    /// release and every power control on that screen takes turns on: see <see cref="SandboxPointerHolds"/>.
    /// </summary>
    internal SandboxPointerHolds Holds =>
        LazyInitializer.EnsureInitialized(ref holds, () => new SandboxPointerHolds(time, logger, Release));

    #endregion

    #region Public Methods

    /// <summary>Runs a command, streaming its output into the run's events, and returns what it printed.</summary>
    public async Task<SandboxCommandResult> Run(
        BuiltinToolCall call,
        string? environment,
        string command,
        string? workingDirectory,
        TimeSpan? timeout,
        CancellationToken cancellationToken)
    {
        var caller = SandboxCaller.Of(call);
        await RefuseWriteFromAClosedConversation(caller, cancellationToken);
        return await RunCommand(caller, environment, command, workingDirectory, timeout, call.Output, cancellationToken);
    }

    private async Task<SandboxCommandResult> RunCommand(
        SandboxCaller caller,
        string? environment,
        string command,
        string? workingDirectory,
        TimeSpan? timeout,
        Func<ToolOutputChunk, Task> output,
        CancellationToken cancellationToken,
        Func<IServiceProvider, Task>? authorizeRetry = null)
    {
        var limit = CommandLimit(timeout);
        return await UseReady<SandboxCommandResult?>(
            caller, environment, limit + commandMargin, screen: false, create: true,
            async lease => await RunCommandOnLease(caller, lease, command, workingDirectory, limit, output, cancellationToken),
            absent: null, cancellationToken, authorizeRetry: authorizeRetry) ?? throw MadeSandboxMissing();
    }

    private async Task<SandboxCommandResult> RunCommandOnLease(
        SandboxCaller caller,
        SandboxLease lease,
        string command,
        string? workingDirectory,
        TimeSpan limit,
        Func<ToolOutputChunk, Task> output,
        CancellationToken cancellationToken)
    {
        CommandTranscript? transcript = null;
        var finished = false;
        int? exitCode = null;
        var timedOut = false;

        try
        {
            await AuthorizeLiveWrite(caller, cancellationToken);

            var gitAccess = await GitFor(caller, cancellationToken);

            // The model wrote the whole command, for its own sandbox; Drover adds no text of its own to it, so a shell
            // reading it can only do what the model could do anyway with a second call. Git credentials go in this one
            // process's environment, never into the command text or a file.
            var request = new CommandRequest
            {
                Program = "/bin/bash",
                Arguments = ["-l", "-c", command],
                WorkingDirectory = string.IsNullOrWhiteSpace(workingDirectory) ? null : workingDirectory,
                Environment = gitAccess.Environment,
                Timeout = limit,
            };
            transcript = new CommandTranscript(
                [lease.Handle.AccessToken, .. gitAccess.Secrets],
                runOptions.Value.MaxToolResultCharacters / 2,
                output);

            await using (await HoldCommands(caller, lease.SandboxId, cancellationToken))
            {
                var seenOutput = false;
                try
                {
                    await foreach (var piece in provider.Run(lease.Handle, request, cancellationToken))
                    {
                        seenOutput = true;
                        exitCode = await transcript.Take(piece) ?? exitCode;
                    }
                }
                catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.TimedOut)
                {
                    logger.LogInformation("A command in sandbox {SandboxId} ran past its {Seconds} seconds and was stopped", lease.SandboxId, limit.TotalSeconds);
                    timedOut = true;
                }
                catch (SandboxProviderException failure)
                {
                    RefuseOrRetry(lease, failure, retry: !seenOutput);
                    throw await PausedUnder(caller, lease.SandboxId)
                        ? new BuiltinToolException(CutOffByPauseSentence)
                        : Refusal(failure);
                }
            }

            await transcript.Finish();
            finished = true;
        }
        finally
        {
            // However the command ended, the command lock is already let go of here, and the sandbox goes back to its
            // idle time. Output already streamed to the run was read from the sandbox, even if the command then failed.
            await Release(caller, lease);

            if (!finished && transcript is { Streamed: true })
            {
                await TaintQuietly(caller, lease);
            }
        }

        await TaintIfRead(caller, readsSandbox: true, lease);
        return new SandboxCommandResult(timedOut ? null : exitCode ?? 0, transcript.Stdout, transcript.Stderr, transcript.Truncated, timedOut, lease.NewSandbox);
    }

    /// <summary>
    /// The git credentials of the bot whose command this is, for this command only. The run is told each value, so it
    /// is scrubbed from everything the run shows or keeps afterwards, a file read back included.
    /// </summary>
    private async Task<GitCommandAccess> GitFor(SandboxCaller caller, CancellationToken cancellationToken)
    {
        var access = await git.ForCommand(caller.Tenant, caller.BotId, cancellationToken);

        foreach (var secret in access.Secrets)
        {
            caller.Call?.RememberSecret(secret);
        }

        return access;
    }

    public async Task<SandboxFileResult> ReadFile(BuiltinToolCall call, string? environment, string path, CancellationToken cancellationToken)
    {
        var caller = SandboxCaller.Of(call);
        var lease = await Acquire(caller, environment, null, screen: false, cancellationToken);
        var maxBytes = deployment.Value.Rules.MaxSandboxFileBytes;
        var bytes = await Using(caller, lease, async () =>
        {
            try
            {
                await using var content = await provider.ReadFile(lease.Handle, path, cancellationToken);
                return await ReadAtMost(content, maxBytes, cancellationToken)
                    ?? throw new BuiltinToolException($"{path} is larger than {maxBytes} bytes, the most this server reads from a sandbox file.");
            }
            catch (SandboxProviderException failure)
            {
                throw Refusal(failure, path);
            }
        });

        await TaintIfRead(caller, readsSandbox: true, lease);
        return new SandboxFileResult(ReadText(bytes, lease.Handle.AccessToken), bytes.Length, lease.NewSandbox);
    }

    public Task<bool> WriteFile(BuiltinToolCall call, string? environment, string path, string content, CancellationToken cancellationToken) =>
        WriteBytes(call, environment, path, Encoding.UTF8.GetBytes(content), cancellationToken);

    /// <summary>
    /// Keeps a screenshot the screen reader could not describe in the bot's sandbox, in <see cref="ScreenshotFolder"/>
    /// under the home folder, named for the call, so the bot can share it with the person. The picture is the
    /// sandbox's own screen, so nothing from outside the sandbox goes in; it is still a write, refused from a
    /// conversation not everyone who can reach the sandbox can see. Returns the path, relative to the home folder.
    /// </summary>
    public async Task<string> KeepScreenshot(BuiltinToolCall call, SandboxScreenshot shot, CancellationToken cancellationToken)
    {
        var path = $"{ScreenshotFolder}/screen-{call.ToolCallId:N}.png";
        await WriteBytes(call, null, path, shot.Png, cancellationToken);
        return path;
    }

    private async Task<bool> WriteBytes(BuiltinToolCall call, string? environment, string path, byte[] bytes, CancellationToken cancellationToken)
    {
        var caller = SandboxCaller.Of(call);
        await RefuseWriteFromAClosedConversation(caller, cancellationToken);
        var maxBytes = deployment.Value.Rules.MaxSandboxFileBytes;

        if (bytes.Length > maxBytes)
        {
            throw new BuiltinToolException($"The content is {bytes.Length} bytes; this server writes at most {maxBytes} bytes to a sandbox file.");
        }

        var lease = await Acquire(caller, environment, null, screen: false, cancellationToken);
        await Using(caller, lease, async () =>
        {
            await AuthorizeLiveWrite(caller, cancellationToken);

            try
            {
                await using (await HoldCommands(caller, lease.SandboxId, cancellationToken))
                {
                    await using var stream = new MemoryStream(bytes, writable: false);
                    await provider.WriteFile(lease.Handle, path, stream, cancellationToken);
                }
            }
            catch (SandboxProviderException failure)
            {
                throw Refusal(failure, path);
            }
        });

        return lease.NewSandbox;
    }

    /// <summary>
    /// Puts a file a person attached into the bot's own sandbox, made on first use, for the bot to work on. Not a tool
    /// call: the server does it while it builds what the model reads, for a bot whose grants let it use a sandbox. The
    /// same file size limit binds it as a bot's own writes. The file's audience is read again under the space's copy
    /// fence, in the same transaction as the check that the sandbox is still there, and the provider is called only
    /// when everyone who can reach the sandbox can still see it. Refusals are <see cref="BuiltinToolException"/>.
    /// </summary>
    public async Task PutFile(SandboxCaller caller, string path, Stream content, long size, Guid fileId, CancellationToken cancellationToken)
    {
        var maxBytes = deployment.Value.Rules.MaxSandboxFileBytes;

        if (size > maxBytes)
        {
            throw new BuiltinToolException($"It is {size} bytes; this server writes at most {maxBytes} bytes to a sandbox file.");
        }

        var lease = await Acquire(caller, null, null, screen: false, cancellationToken);
        await Using(caller, lease, async () =>
        {
            try
            {
                await using (await HoldCommands(caller, lease.SandboxId, cancellationToken))
                {
                    await AuthorizeCopy(caller, lease, fileId, cancellationToken);
                    await provider.WriteFile(lease.Handle, path, content, cancellationToken);
                }
            }
            catch (SandboxProviderException failure)
            {
                throw Refusal(failure, path);
            }
        });
    }

    /// <summary>
    /// Hands the file at <paramref name="path"/>, and nothing else in the sandbox, to <paramref name="keep"/> as it is
    /// read, for a bot sharing it into its conversation. A file that holds the sandbox's access token is refused. It is
    /// a read of the sandbox like any other, so it taints the run as one would.
    /// </summary>
    public async Task<T> CopyOut<T>(
        BuiltinToolCall call,
        string? environment,
        string path,
        Func<Stream, Task<T>> keep,
        CancellationToken cancellationToken)
    {
        var caller = SandboxCaller.Of(call);
        var lease = await Acquire(caller, environment, null, screen: false, cancellationToken);
        var kept = await Using(caller, lease, async () =>
        {
            try
            {
                await using var content = await provider.ReadFile(lease.Handle, path, cancellationToken);
                await using var guarded = new TokenGuardStream(content, lease.Handle.AccessToken);
                return await keep(guarded);
            }
            catch (SandboxProviderException failure)
            {
                throw Refusal(failure, path);
            }
        });

        await TaintIfRead(caller, readsSandbox: true, lease);
        return kept;
    }

    public async Task<SandboxListResult> ListFiles(BuiltinToolCall call, string? environment, string path, CancellationToken cancellationToken)
    {
        var caller = SandboxCaller.Of(call);
        var lease = await Acquire(caller, environment, null, screen: false, cancellationToken);
        var entries = await Using(caller, lease, async () =>
        {
            try
            {
                return await provider.ListFiles(lease.Handle, path, cancellationToken);
            }
            catch (SandboxProviderException failure)
            {
                throw Refusal(failure, path);
            }
        });

        await TaintIfRead(caller, readsSandbox: true, lease);
        return new SandboxListResult([.. entries.Take(MaxEntries)], entries.Count > MaxEntries, lease.NewSandbox);
    }

    #endregion

    #region Computer Use

    /// <summary>
    /// A screenshot of the bot's sandbox screen. What it shows is read from the sandbox like a file, so it taints the
    /// run when the sandbox can reach the network; no redaction can reach into its pixels.
    /// </summary>
    public Task<SandboxScreenshot> Screenshot(BuiltinToolCall call, CancellationToken cancellationToken) =>
        Screenshot(SandboxCaller.Of(call), wake: true, cancellationToken);

    /// <summary>
    /// A screenshot of the bot's sandbox screen. A passive refresh only uses a running sandbox and leaves its idle
    /// deadline and state alone.
    /// </summary>
    public async Task<SandboxScreenshot> Screenshot(
        SandboxCaller caller,
        bool wake,
        CancellationToken cancellationToken,
        Func<IServiceProvider, Task>? authorizeRetry = null)
    {
        if (!wake)
        {
            var running = await FindRunningScreen(caller, cancellationToken);
            return await TakeScreenshot(caller, running, cancellationToken);
        }

        return await UseReady<SandboxScreenshot?>(
            caller, null, desktopMargin, screen: true, create: true,
            async lease =>
            {
                var shot = await Using(caller, lease, () => TakeScreenshot(caller, lease, cancellationToken));
                await TaintIfRead(caller, readsSandbox: true, lease);
                return shot;
            },
            absent: null, cancellationToken, authorizeRetry: authorizeRetry) ?? throw MadeSandboxMissing();
    }

    /// <summary>
    /// The picture of the leased sandbox's screen. A bot's capture holds the sandbox's command lock, which person
    /// input takes before the screen's gate, so no press can begin between letting go of a person's buttons and the
    /// picture.
    /// </summary>
    private async Task<SandboxScreenshot> TakeScreenshot(SandboxCaller caller, SandboxLease lease, CancellationToken cancellationToken)
    {
        try
        {
            var png = !caller.OfARun
                ? await Capture(lease, cancellationToken)
                : await CaptureForBot(caller, lease, cancellationToken);
            var (width, height) = DesktopCommands.ReadPngSize(png)
                ?? throw new BuiltinToolException("The screenshot did not come out as a PNG image.");
            return new SandboxScreenshot(png, width, height, lease.NewSandbox);
        }
        catch (Exception)
        {
            displays.Forget(lease.Handle.SpaceId, lease.SandboxId);
            throw;
        }
    }

    public async Task<IReadOnlyList<ToolApprovalDetail>> DescribeSecret(
        BuiltinToolCall call,
        CancellationToken cancellationToken)
    {
        var arguments = ComputerTools.ReadSecret(call.Arguments);
        var caller = SandboxCaller.Of(call);
        var lease = await AcquireScreen(caller, create: true, cancellationToken) ?? throw MadeSandboxMissing();
        var details = await Using<IReadOnlyList<ToolApprovalDetail>>(caller, lease, async () =>
        {
            string windowId;
            string title;
            string? origin;

            await using (await HoldCommands(caller, lease.SandboxId, cancellationToken))
            {
                windowId = (await ReadOnScreen(
                    lease,
                    DesktopCommands.ActiveWindow(),
                    "read the active window",
                    cancellationToken)).Trim();
                title = ClipWindowTitle(await ReadOnScreen(
                    lease,
                    DesktopCommands.ActiveWindowTitle(),
                    "read the active window title",
                    cancellationToken));
                origin = ReadOrigin(await ReadOnScreen(
                    lease,
                    DesktopCommands.BrowserOrigin(),
                    "read the browser address",
                    cancellationToken));
            }

            if (windowId.Length is 0 or > 40 || !windowId.All(char.IsDigit))
            {
                throw new BuiltinToolException("The active window could not be identified, so this request was not shown.");
            }

            await caller.Tenant.Transact(
                services => services.GetRequiredService<ToolCallRepository>().SetSecretWindow(
                    call.ToolCallId,
                    lease.SandboxId,
                    windowId,
                    title,
                    origin,
                    cancellationToken),
                cancellationToken);
            cancellationToken.ThrowIfCancellationRequested();

            List<ToolApprovalDetail> windowDetails =
            [
                new(ToolApprovalRequested.SecretWindowTitleDetail, title),
            ];
            if (origin is not null)
            {
                windowDetails.Add(new ToolApprovalDetail(ToolApprovalRequested.SecretOriginDetail, origin));
            }

            return windowDetails;
        });
        await TaintIfRead(caller, readsSandbox: true, lease);
        return details;
    }

    public async Task<SandboxScreenshot> SecretScreenshot(
        SandboxCaller caller,
        Guid sandboxId,
        CancellationToken cancellationToken)
    {
        var lease = await AcquireScreen(caller, create: false, cancellationToken, sandboxId)
            ?? throw new BuiltinToolException(MovedSentence);
        return await Using(caller, lease, async () =>
        {
            byte[] png;
            await using (await HoldCommands(caller, sandboxId, cancellationToken))
            {
                png = await Capture(lease, cancellationToken);
            }

            var (width, height) = DesktopCommands.ReadPngSize(png)
                ?? throw new BuiltinToolException("The screenshot did not come out as a PNG image.");
            cancellationToken.ThrowIfCancellationRequested();
            return new SandboxScreenshot(png, width, height, lease.NewSandbox);
        });
    }

    /// <summary>Takes the picture on the screen of the leased sandbox and reads it, removing the file after.</summary>
    private async Task<byte[]> Capture(SandboxLease lease, CancellationToken cancellationToken)
    {
        var path = $"/tmp/drover-screen-{Guid.NewGuid():N}.png";
        var maxBytes = deployment.Value.Rules.MaxSandboxFileBytes;
        await RunOnScreen(lease, DesktopCommands.Screenshot(path), "take the screenshot", cancellationToken, retry: true);

        try
        {
            await using var content = await provider.ReadFile(lease.Handle, path, cancellationToken);
            return await ReadAtMost(content, maxBytes, cancellationToken)
                ?? throw new BuiltinToolException($"The screenshot is larger than {maxBytes} bytes, the most this server reads from a sandbox.");
        }
        catch (SandboxProviderException failure)
        {
            throw Refusal(failure);
        }
        finally
        {
            await RemoveQuietly(lease, path);
        }
    }

    /// <summary>
    /// A bot's picture of the screen, taken under the sandbox's command lock, which lets go of every button a person
    /// holds on it first.
    /// </summary>
    private async Task<byte[]> CaptureForBot(
        SandboxCaller caller,
        SandboxLease lease,
        CancellationToken cancellationToken)
    {
        await using (await HoldCommands(caller, lease.SandboxId, cancellationToken))
        {
            return await Capture(lease, cancellationToken);
        }
    }

    /// <summary>
    /// Runs one mouse or keyboard action on the bot's sandbox screen. The command is a program and its arguments, built
    /// by <see cref="DesktopCommands"/>; its output is not read, so nothing from the sandbox comes back with it.
    /// </summary>
    public async Task<bool> Act(BuiltinToolCall call, CommandRequest action, string doing, CancellationToken cancellationToken)
    {
        var caller = SandboxCaller.Of(call);
        await RefuseWriteFromAClosedConversation(caller, cancellationToken);
        return await Act(caller, action, doing, create: true, cancellationToken) ?? throw MadeSandboxMissing();
    }

    /// <summary>
    /// One action on the screen for a bot. Null when <paramref name="create"/> is false and there is no sandbox yet;
    /// otherwise whether the sandbox is a new one.
    /// </summary>
    public Task<bool?> Act(
        SandboxCaller caller,
        CommandRequest action,
        string doing,
        bool create,
        CancellationToken cancellationToken) =>
        UseReady<bool?>(
            caller, null, desktopMargin, screen: true, create,
            async lease =>
            {
                await Using(caller, lease, async () =>
                {
                    await AuthorizeLiveWrite(caller, cancellationToken);
                    await using (await HoldCommands(caller, lease.SandboxId, cancellationToken))
                    {
                        await RunOnScreen(lease, action, doing, cancellationToken, retry: true);
                    }
                });
                return lease.NewSandbox;
            },
            absent: null, cancellationToken);

    /// <summary>
    /// One action of a person on the bot's screen, never making a sandbox. Null when the bot has no sandbox yet. The
    /// sandbox is made ready before the command lock is taken, so the network lock never stacks on the command lock's
    /// place in the space's bound. Preparation that can resume first passes the power fence. <paramref name="around"/> then
    /// runs under that physical sandbox's gate: it is handed the lease of that row (never another sandbox), the action
    /// runs, and the buttons are let go of on the exact sandbox acquired. The admission checks inside
    /// <paramref name="around"/> still decide whether anything is sent. The lease is released after that work unwinds.
    /// </summary>
    internal async Task<bool?> Act(
        SandboxCaller caller,
        CommandRequest action,
        string doing,
        Func<ScreenUse, Task> around,
        CancellationToken cancellationToken,
        Func<IServiceProvider, Task>? authorizeRetry = null,
        PowerSample? inputEpoch = null)
    {
        if (await Locate(caller, null, create: false, cancellationToken) is not { } target)
        {
            return null;
        }

        return await UseReady<bool?>(
            caller, null, desktopMargin, screen: true, create: false,
            lease => RunPersonInput(caller, lease, action, doing, around, cancellationToken),
            absent: null, cancellationToken, only: target.Row.Id, authorizeRetry, inputEpoch)
            ?? throw new BuiltinToolException(MovedSentence);
    }

    private async Task<bool?> RunPersonInput(
        SandboxCaller caller,
        SandboxLease lease,
        CommandRequest action,
        string doing,
        Func<ScreenUse, Task> around,
        CancellationToken cancellationToken)
    {
        var sandboxId = lease.SandboxId;
        var gate = default(SandboxCommandGate?);
        try
        {
            LeaseHeld?.Invoke();
            gate = await HoldCommands(caller, sandboxId, cancellationToken);
            await around(new ScreenUse(
                sandboxId,
                () => Task.FromResult(lease.Handle.ProviderSandboxId),
                async () =>
                {
                    await AuthorizeLiveWrite(caller, cancellationToken);
                    await RunOnScreen(lease, action, doing, cancellationToken, retry: true);
                    cancellationToken.ThrowIfCancellationRequested();
                },
                (buttons, _) => LetGo(lease, buttons)));
        }
        finally
        {
            await using (gate)
            {
                await Release(caller, lease, holdsCommandLock: gate is not null);
            }
        }

        return lease.NewSandbox;
    }

    public async Task<string?> TypeSecret(
        SandboxCaller caller,
        Guid sandboxId,
        string windowId,
        ComputerTools.SecretInputArguments arguments,
        string value,
        Func<Task<string?>> authorize,
        CancellationToken cancellationToken)
    {
        if (await authorize() is { } refused)
        {
            return refused;
        }

        var lease = await AcquireScreen(caller, create: false, cancellationToken, sandboxId);
        if (lease is null)
        {
            return "This secret request's sandbox is no longer here, so nothing was typed.";
        }

        return await Using(caller, lease, async () =>
        {
            string? note = null;
            var finished = false;
            try
            {
                await using (await HoldCommands(caller, sandboxId, cancellationToken))
                {
                    if (await authorize() is { } refusal)
                    {
                        note = refusal;
                    }
                    else
                    {
                        await RunOnScreen(
                            lease,
                            DesktopCommands.Click(arguments.X, arguments.Y, MouseButton.Left, twice: false),
                            "click the chosen point",
                            cancellationToken);
                        var active = (await ReadOnScreen(
                            lease,
                            DesktopCommands.ActiveWindow(),
                            "check the active window",
                            cancellationToken)).Trim();

                        if (!string.Equals(active, windowId, StringComparison.Ordinal))
                        {
                            note = "The window changed at that point, so nothing was typed.";
                        }
                        else
                        {
                            await RunOnScreen(
                                lease,
                                DesktopCommands.TypePassword(value),
                                "type the value",
                                cancellationToken);
                            if (arguments.Submit)
                            {
                                await RunOnScreen(
                                    lease,
                                    DesktopCommands.Key(["enter"]),
                                    "press Enter",
                                    cancellationToken);
                            }
                        }
                    }
                }

                finished = true;
            }
            finally
            {
                if (holds is { } held)
                {
                    try
                    {
                        await held.ReleaseAll(caller.Tenant.SpaceId, sandboxId, cancellationToken);
                    }
                    catch (Exception failure) when (!finished)
                    {
                        logger.LogWarning(
                            "Held buttons on sandbox {SandboxId} could not be released after secret input: {Failure}",
                            sandboxId, failure.GetType().Name);
                    }
                }
            }

            cancellationToken.ThrowIfCancellationRequested();
            return note;
        });
    }

    /// <summary>
    /// Lets go of a mouse button a person pressed, on the physical sandbox it was pressed on: the row is read by its
    /// id in its space, never through a bot, so a bot that was removed or now shares another sandbox changes nothing,
    /// and a button pressed on one sandbox is never let go of on another. It makes no sandbox, starts no display, takes
    /// no command lock, and does not count as use, so it waits on nothing a bot is running, and no setting refuses it:
    /// letting go is not use. One deadline of <see cref="DesktopCommands.ReleaseLimit"/> covers the lookup and the
    /// provider's work. The answer is <see cref="ReleaseOutcome.Gone"/> when the row is missing, out of use or
    /// destroyed, or names another provider sandbox than the one pressed; <see cref="ReleaseOutcome.Unreachable"/>
    /// when it says the sandbox is paused or expired or has no token, and the button is still to be let go of. A
    /// failure of the command itself, or of the deadline, is thrown.
    /// </summary>
    internal async Task<ReleaseOutcome> Release(PointerPress held, CancellationToken cancellationToken)
    {
        using var deadline = new CancellationTokenSource(DesktopCommands.ReleaseLimit, time);
        using var bound = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, deadline.Token);
        // The space's own scope, not the person's: letting go never depends on who pressed or what they may do now.
        var tenant = scopes.For(held.SpaceId, Audience.Everyone);
        var (outcome, handle) = await tenant.Transact(
            services => FindPressed(services, held, bound.Token),
            bound.Token);

        if (handle is null)
        {
            return outcome;
        }

        if (outcome is not ReleaseOutcome.Released && await AskProvider(handle, bound.Token) is { } state)
        {
            return state;
        }

        var network = new NetworkPolicy(NetworkAccess.Off, []);
        var lease = new SandboxLease(
            held.SandboxId,
            handle,
            network,
            defaultIdle,
            defaultIdle,
            NewSandbox: false,
            time.GetUtcNow() + defaultIdle);
        await RunOnScreen(lease, DesktopCommands.Release([held.Button]), "let go of the mouse button", bound.Token);
        return ReleaseOutcome.Released;
    }

    /// <summary>
    /// Hands the bot's screen back from a person: <paramref name="work"/> (storing the answer) runs under the gate of
    /// the bot's sandbox's screen, after any input under way on it has ended and every mouse button a person holds on
    /// it is let go of, so no bot is woken with a button down. Input that waited for the gate is refused. When a button
    /// cannot be confirmed let go of, nothing is stored and the answer is <paramref name="refused"/>: the screen is
    /// never handed back with a button down.
    /// </summary>
    internal async Task<T> HandOver<T>(
        SandboxCaller person,
        Func<Task<T>> work,
        Func<T> refused,
        CancellationToken cancellationToken)
    {
        if (await CurrentSandbox(person, cancellationToken) is not { } sandboxId)
        {
            return await work();
        }

        var answer = default(T)!;
        var released = await Holds.RunWhileReleased(
            person.Tenant.SpaceId,
            sandboxId,
            required: true,
            async begin =>
            {
                begin();
                answer = await work();
            },
            cancellationToken);

        if (released)
        {
            return answer;
        }

        logger.LogWarning(
            "A screen was not handed back: a mouse button on sandbox {SandboxId} could not be let go of",
            sandboxId);
        return refused();
    }

    /// <summary>The id of the sandbox the bot's input would reach now, or null when there is none to reach.</summary>
    public async Task<Guid?> CurrentSandbox(SandboxCaller person, CancellationToken cancellationToken)
    {
        try
        {
            return (await Locate(person, null, create: false, cancellationToken, allowPaused: true))?.Row.Id;
        }
        catch (BuiltinToolException)
        {
            logger.LogDebug("Bot {BotId} has no sandbox that input would reach", person.BotId);
            return null;
        }
    }

    /// <summary>
    /// Lets go of every held button as the server stops, within the stop's bound and <paramref name="host"/>. Called
    /// from the host's stop, while a release can still open its tenant scope, and again as the control service is
    /// disposed, where it does nothing more.
    /// </summary>
    internal Task StopHolds(CancellationToken host) => holds?.Stop(host) ?? Task.CompletedTask;

    /// <summary>
    /// The pressed sandbox's row, read by its id, and a handle to it when a release can be sent now; otherwise why
    /// not. Only a row that still names the provider sandbox that was pressed gets a handle.
    /// </summary>
    private async Task<(ReleaseOutcome Outcome, SandboxHandle? Handle)> FindPressed(
        IServiceProvider services,
        PointerPress held,
        CancellationToken cancellationToken)
    {
        var row = await services.GetRequiredService<SandboxRepository>().FindSandbox(held.SandboxId, cancellationToken);

        // Destroyed is written only once the provider destroyed the sandbox or no longer had it, so it confirms the
        // display is gone. A row that is not there any more cannot be reached either way.
        if (row is null or { State: SandboxState.Destroyed }
            || IsForeign(row.Provider)
            || (held.ProviderSandboxId.Length > 0 && row.ProviderSandboxId != held.ProviderSandboxId))
        {
            return (ReleaseOutcome.Gone, null);
        }

        if (row is not { AccessSecretId: { } secretId, ProviderSandboxId.Length: > 0 })
        {
            return (ReleaseOutcome.Unreachable, null);
        }

        var token = await services.GetRequiredService<ISecretVault>().Reveal(secretId, cancellationToken);
        var handle = new SandboxHandle(row.ProviderSandboxId, held.SpaceId, row.OwnerBotId, token);

        // A running row is sent the release at once. Any other (paused, expired, retiring) is asked about at the
        // provider first: a press may have woken a sandbox its row still calls paused, and a retiring one may not
        // have been destroyed yet.
        return row is { State: SandboxState.Running } && row.ExpiresAt > time.GetUtcNow()
            ? (ReleaseOutcome.Released, handle)
            : (ReleaseOutcome.Unreachable, handle);
    }

    /// <summary>
    /// The exact sandbox's state at the provider, which wakes nothing: null when it runs, so the release is sent;
    /// <see cref="ReleaseOutcome.Gone"/> when the provider no longer has it; otherwise
    /// <see cref="ReleaseOutcome.Unreachable"/>.
    /// </summary>
    private async Task<ReleaseOutcome?> AskProvider(SandboxHandle handle, CancellationToken cancellationToken)
    {
        try
        {
            var info = await provider.Describe(handle, cancellationToken);

            return info.State switch
            {
                ProviderSandboxState.Running => null,
                ProviderSandboxState.Gone => ReleaseOutcome.Gone,
                _ => ReleaseOutcome.Unreachable,
            };
        }
        catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.NotFound)
        {
            logger.LogInformation("A held sandbox is gone at the provider: {Failure}", failure.Failure);
            return ReleaseOutcome.Gone;
        }
        catch (SandboxProviderException failure)
        {
            logger.LogInformation("A held sandbox could not be described: {Failure}", failure.Failure);
            return ReleaseOutcome.Unreachable;
        }
    }

    /// <summary>
    /// Lets go of buttons on the sandbox a person's action acquired, through the handle it used, whatever its row
    /// says: the action may have resumed a sandbox whose row still reads as paused. One deadline of
    /// <see cref="DesktopCommands.ReleaseLimit"/>, and the request's own cancellation does not end it.
    /// </summary>
    private async Task<ReleaseOutcome> LetGo(SandboxLease lease, IReadOnlyList<MouseButton> buttons)
    {
        using var deadline = new CancellationTokenSource(DesktopCommands.ReleaseLimit, time);
        await RunOnScreen(lease, DesktopCommands.Release(buttons), "let go of the mouse button", deadline.Token);
        return ReleaseOutcome.Released;
    }

    /// <summary>
    /// The bot's own sandbox, which must have a screen, with its display and desktop session running. Null when
    /// <paramref name="create"/> is false and the bot has no sandbox yet. With <paramref name="only"/>, it is that
    /// sandbox or nothing is done.
    /// </summary>
    private async Task<SandboxLease?> AcquireScreen(
        SandboxCaller caller,
        bool create,
        CancellationToken cancellationToken,
        Guid? only = null)
    {
        if (await Prepare(caller, null, desktopMargin, screen: true, create, cancellationToken, only) is not { } lease)
        {
            return null;
        }

        await EnsureLeasedDisplay(caller, lease, cancellationToken);
        return lease;
    }

    private async Task EnsureLeasedDisplay(
        SandboxCaller caller, SandboxLease lease, CancellationToken cancellationToken)
    {
        try
        {
            await EnsureDisplay(lease, cancellationToken);
        }
        catch (Exception)
        {
            await Release(caller, lease);
            throw;
        }
    }

    private async Task<SandboxLease> FindRunningScreen(SandboxCaller caller, CancellationToken cancellationToken)
    {
        if (await Locate(caller, null, create: false, cancellationToken) is not { Token: { } token, Row.State: SandboxState.Running } target
            || target.Row.ExpiresAt <= time.GetUtcNow())
        {
            throw new BuiltinToolException("The sandbox is not running. Start or resume it to see the screen.");
        }

        if (!DesktopFor(target.Owner))
        {
            throw NoScreen(target.Owner);
        }

        var idle = IdleFor(target.Owner);
        var handle = new SandboxHandle(target.Row.ProviderSandboxId, target.SpaceId, target.Owner.Id, token);
        // A passive refresh applies the rules like any other use: a bot whose rules changed since its sandbox last
        // took them gets them set before anything runs on it, without waking or retiming a sandbox that is fine.
        var applied = await ApplyNetwork(
            caller, target.Row.Id, handle, resumedAt: null, keepFor: null, resumedPaused: false, cancellationToken);
        // Nothing is resumed or retimed, so the lease's time is the one the row already records, and nothing is written.
        var lease = new SandboxLease(target.Row.Id, handle, applied, idle, idle, NewSandbox: false, target.Row.ExpiresAt ?? time.GetUtcNow());
        await EnsureDisplay(lease, cancellationToken);
        return lease;
    }

    private async Task EnsureDisplay(SandboxLease lease, CancellationToken cancellationToken)
    {
        var spaceId = lease.Handle.SpaceId;
        if (displays.Find(spaceId, lease.SandboxId) is true)
        {
            return;
        }

        if (await RunQuietly(lease, DesktopCommands.StartDisplay(), cancellationToken, retry: true) is not 0 and var exitCode)
        {
            if (exitCode is DesktopCommands.MissingDesktopSoftware)
            {
                throw new BuiltinToolException(
                    "This sandbox lacks screen software. Rebuild it to add a screen. Rebuilding removes its files.");
            }

            // 3: the display never answered. 4: no desktop session came up. -1: the start ran out of time.
            logger.LogWarning("The screen of sandbox {SandboxId} did not start: its start script ended with {ExitCode}", lease.SandboxId, exitCode);
            throw new BuiltinToolException(
                "The sandbox's screen did not start. Try again in a moment; if it keeps failing, rebuild the sandbox to get a new one.");
        }

        displays.Remember(spaceId, lease.SandboxId, true, time.GetTimestamp());
        screensStarted.Remember(spaceId, lease.SandboxId, true, time.GetTimestamp());
    }

    /// <summary>
    /// Starts the screen of the leased sandbox when it has one and it was not started, or tried, since the sandbox
    /// last came up, so a command that uses the display (<c>DISPLAY=:0</c>, <c>scrot</c>, a browser) finds it running
    /// without a screen action first. Best effort: a start that fails is logged and the use goes on,
    /// and the next screen action starts it as before. A start that is cancelled lets go of the lease and is thrown.
    /// </summary>
    private async Task StartScreenQuietly(SandboxCaller caller, SandboxLease lease, CancellationToken cancellationToken)
    {
        var spaceId = lease.Handle.SpaceId;
        if (!lease.Screen || screensStarted.Find(spaceId, lease.SandboxId) is not null)
        {
            return;
        }

        var started = false;

        try
        {
            var exitCode = await RunQuietly(lease, DesktopCommands.StartDisplay(), cancellationToken);
            started = exitCode is 0;
            if (!started)
            {
                logger.LogWarning("The screen of sandbox {SandboxId} did not start with it: its start script ended with {ExitCode}", lease.SandboxId, exitCode);
            }
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            await Release(caller, lease);
            throw;
        }
        catch (Exception failure)
        {
            logger.LogWarning(
                "The screen of sandbox {SandboxId} did not start with it: {Failure}",
                lease.SandboxId,
                failure is SandboxProviderException refused ? refused.Failure.ToString() : failure.GetType().Name);
        }

        if (started)
        {
            displays.Remember(spaceId, lease.SandboxId, true, time.GetTimestamp());
        }

        screensStarted.Remember(spaceId, lease.SandboxId, started, time.GetTimestamp());
    }

    private async Task RunOnScreen(
        SandboxLease lease, CommandRequest command, string doing, CancellationToken cancellationToken, bool retry = false)
    {
        try
        {
            if (await RunQuietly(lease, command, cancellationToken, retry) is not 0)
            {
                throw new BuiltinToolException($"The sandbox could not {doing}.");
            }
        }
        catch (Exception)
        {
            displays.Forget(lease.Handle.SpaceId, lease.SandboxId);
            throw;
        }
    }

    /// <summary>Runs a command and returns its exit code, or -1 when it ran out of time. Its output is never read.</summary>
    private async Task<int> RunQuietly(
        SandboxLease lease, CommandRequest command, CancellationToken cancellationToken, bool retry = false)
    {
        var exitCode = -1;
        var seenOutput = false;

        try
        {
            await foreach (var output in provider.Run(lease.Handle, command, cancellationToken))
            {
                seenOutput = true;
                if (output is CommandExited exited)
                {
                    exitCode = exited.ExitCode;
                }
            }
        }
        catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.TimedOut)
        {
            logger.LogInformation("A desktop command in sandbox {SandboxId} ran past its time limit", lease.SandboxId);
            return -1;
        }
        catch (SandboxProviderException failure)
        {
            RefuseOrRetry(lease, failure, retry && !seenOutput);
            throw Refusal(failure);
        }

        return exitCode;
    }

    private void RefuseOrRetry(SandboxLease lease, SandboxProviderException failure, bool retry)
    {
        if (failure.Failure is SandboxFailure.NotRunning or SandboxFailure.NotFound)
        {
            ForgetMemos(lease.Handle.SpaceId, lease.SandboxId);
            if (retry && lease.ReusedExtension && failure.OperationNotStarted)
            {
                throw new RetryBeforeStartException(failure.Failure);
            }
        }
    }

    private async Task<string> ReadOnScreen(
        SandboxLease lease,
        CommandRequest command,
        string doing,
        CancellationToken cancellationToken)
    {
        var exitCode = 0;
        using var text = new MemoryStream();
        var completed = false;

        try
        {
            await foreach (var output in provider.Run(lease.Handle, command, cancellationToken))
            {
                switch (output)
                {
                    case CommandStdout stdout:
                        if (text.Length + stdout.Data.Length > 4096)
                        {
                            throw new BuiltinToolException(
                                $"The sandbox returned too much text when trying to {doing}.");
                        }

                        await text.WriteAsync(stdout.Data, cancellationToken);
                        break;
                    case CommandExited exited:
                        exitCode = exited.ExitCode;
                        break;
                }
            }

            if (exitCode != 0)
            {
                throw new BuiltinToolException($"The sandbox could not {doing}.");
            }

            completed = true;
            return Encoding.UTF8.GetString(text.ToArray()).Replace("\0", string.Empty, StringComparison.Ordinal);
        }
        catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.TimedOut)
        {
            throw new BuiltinToolException($"The sandbox could not {doing} in time.");
        }
        catch (SandboxProviderException failure)
        {
            RefuseOrRetry(lease, failure, retry: false);
            throw Refusal(failure);
        }
        finally
        {
            if (!completed)
            {
                displays.Forget(lease.Handle.SpaceId, lease.SandboxId);
            }
        }
    }

    private static string ClipWindowTitle(string title)
    {
        var clean = new string([.. title.Trim().Where(character => !char.IsControl(character))]);
        return clean.Length <= 120 ? clean : clean[..120];
    }

    private static string? ReadOrigin(string text)
    {
        var clean = text.Trim();
        return Uri.TryCreate(clean, UriKind.Absolute, out var address)
            && address.Scheme is "http" or "https"
                ? $"{address.Scheme}://{address.Authority}"
                : null;
    }

    /// <summary>Removes a file Drover made in the sandbox. A failure is logged, not passed on: the file is in /tmp.</summary>
    private async Task RemoveQuietly(SandboxLease lease, string path)
    {
        try
        {
            if (await RunQuietly(lease, DesktopCommands.Remove(path), CancellationToken.None) != 0)
            {
                displays.Forget(lease.Handle.SpaceId, lease.SandboxId);
            }
        }
        catch (BuiltinToolException)
        {
            displays.Forget(lease.Handle.SpaceId, lease.SandboxId);
            logger.LogInformation("A screenshot file in sandbox {SandboxId} was not removed", lease.SandboxId);
        }
    }

    #endregion

    #region A Person's Controls

    /// <summary>
    /// Runs a person's command in the bot's own sandbox, made on first use, and returns what it printed. Nothing
    /// streams anywhere: the person sees the result. The output is scrubbed of the access token like a bot's.
    /// </summary>
    public Task<SandboxCommandResult> Run(
        SandboxCaller person,
        string command,
        TimeSpan limit,
        CancellationToken cancellationToken,
        Func<IServiceProvider, Task>? authorizeRetry = null) =>
        RunCommand(person, null, command, null, limit, _ => Task.CompletedTask, cancellationToken, authorizeRetry);

    /// <summary>
    /// Pauses the bot's sandbox, keeping its files, and holds it paused: no bot's work uses it until a person does
    /// (<see cref="Sandbox.PausedByPersonAt"/>). False when it has none to pause. With <paramref name="only"/>, it is
    /// that sandbox or nothing is done; <paramref name="begin"/> is called once that is checked, just before the
    /// provider is asked.
    /// </summary>
    public async Task<bool> Pause(
        SandboxCaller person,
        CancellationToken cancellationToken,
        Guid? only = null,
        Action? begin = null,
        Func<IServiceProvider, Task>? authorize = null)
    {
        await LookingForPower(cancellationToken);
        var found = await Locate(person, null, create: false, cancellationToken, authorize: authorize);
        RefuseWhenGone(found, only);

        if (found is { } located)
        {
            RefuseWhenMoved(located, only);
        }

        if (found is not { Token: { } token } target || target.Row.State is SandboxState.Creating)
        {
            return false;
        }

        begin?.Invoke();

        // The network lock is held from before the rules are cleared until the pause is recorded, so a concurrent
        // apply cannot set the rules on a sandbox that is being paused, or re-record them after the pause is recorded.
        await using var gate = await TakeNetworkLock(person.Tenant.SpaceId, target.Row.Id, cancellationToken);

        // Cleared before the provider is asked, so a crash or a refusal between the two leaves the rules unknown and
        // the next use sets them again. The person's pause is recorded in the same write, so a bot's work that looks
        // for the sandbox from here on is refused before it can resume it; it is put back if the provider refuses.
        var pausedAt = time.GetUtcNow();
        var preClear = await person.Tenant.Transact(
            async services =>
            {
                var row = await services.GetRequiredService<SandboxRepository>()
                    .GetSandboxForUpdate(target.Row.Id, CancellationToken.None);
                if (row is null)
                {
                    return (Found: false, Before: (DateTimeOffset?)null);
                }

                var before = row.PausedByPersonAt;
                row.AppliedNetwork = null;
                row.PausedByPersonAt = pausedAt;
                return (Found: true, Before: before);
            },
            CancellationToken.None);

        if (!preClear.Found)
        {
            return false;
        }

        ForgetMemos(target.SpaceId, target.Row.Id);
        try
        {
            await provider.Pause(new SandboxHandle(target.Row.ProviderSandboxId, target.SpaceId, target.Owner.Id, token), cancellationToken);
        }
        catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.NotFound)
        {
            // A sandbox the provider no longer has is gone in every state: no pause can bring it back.
            logger.LogInformation("Sandbox {SandboxId} of bot {BotId} was gone at the provider when a person paused it", target.Row.Id, target.Owner.Id);
            await Retire(person.Tenant, target.Row.Id, cancellationToken);
            return false;
        }
        catch (SandboxProviderException failure)
        {
            // The provider said it did not pause, so the bots are not held back by a pause that did not happen. A pause
            // cancelled or failed in any other way may have happened, so it stays recorded until a person uses the
            // sandbox.
            await ForgetPauseQuietly(person, target.Row.Id, pausedAt, preClear.Before);
            throw Refusal(failure);
        }

        // A running sandbox becomes paused; one already paused stays. A row retired or destroyed while the provider
        // worked is left alone, so a pause cannot bring back a sandbox taken out of use. The rules stay unknown.
        return await person.Tenant.Transact(
            async services =>
            {
                if (await services.GetRequiredService<SandboxRepository>()
                    .GetSandboxForUpdate(target.Row.Id, CancellationToken.None) is not { } row)
                {
                    return false;
                }

                row.AppliedNetwork = null;

                if (row.State is SandboxState.Running or SandboxState.Paused)
                {
                    row.State = SandboxState.Paused;
                    row.ExpiresAt = time.GetUtcNow();
                }

                return row.State is SandboxState.Paused;
            },
            CancellationToken.None);
    }

    /// <summary>
    /// Resumes the bot's paused sandbox, or keeps a running one. False when it has none; nothing is made. With
    /// <paramref name="only"/>, it is that sandbox or nothing is done, and one the provider lost is not replaced here.
    /// </summary>
    public async Task<bool> Resume(
        SandboxCaller person,
        CancellationToken cancellationToken,
        Guid? only = null,
        Func<IServiceProvider, Task>? authorize = null)
    {
        await LookingForPower(cancellationToken);

        if (await Prepare(person, null, null, screen: false, create: false, cancellationToken, only, authorize)
            is not { } lease)
        {
            return false;
        }

        await Finish(person, lease, readsSandbox: false, cancellationToken);
        return true;
    }

    /// <summary>
    /// Stops everything running in the bot's sandbox and keeps its files: a paused one is started first, then one fixed
    /// command (<see cref="SandboxCommands.StopEverything"/>) ends every process of the sandbox's user. Its output is
    /// not read and its exit code means nothing. A screen comes back on its next request, as after a resume from disk.
    /// False when it has none; nothing is made. With <paramref name="only"/>, it is that sandbox or nothing is done;
    /// <paramref name="begin"/> is called once it is running, just before everything is stopped.
    /// </summary>
    public async Task<bool> Restart(
        SandboxCaller person,
        CancellationToken cancellationToken,
        Guid? only = null,
        Action? begin = null,
        Func<IServiceProvider, Task>? authorize = null)
    {
        await LookingForPower(cancellationToken);

        if (await Prepare(person, null, null, screen: false, create: false, cancellationToken, only, authorize)
            is not { } lease)
        {
            return false;
        }

        try
        {
            begin?.Invoke();
            // No command lock: what this stops may be a command holding it. The stop's own shell ends with the rest.
            await RunQuietly(lease, SandboxCommands.StopEverything(), cancellationToken);
            logger.LogInformation("A person restarted sandbox {SandboxId} of bot {BotId}", lease.SandboxId, person.BotId);
        }
        catch (Exception)
        {
            await Release(person, lease);
            throw;
        }

        // The stop ended the screen with everything else, so it is started again as after a resume.
        displays.Forget(person.Tenant.SpaceId, lease.SandboxId);
        screensStarted.Forget(person.Tenant.SpaceId, lease.SandboxId);
        await StartScreenQuietly(person, lease, cancellationToken);

        await Finish(person, lease, readsSandbox: false, cancellationToken);
        return true;
    }

    /// <summary>
    /// Replaces the bot's sandbox with a fresh one, made before the old one is taken away, so a reset that cannot make
    /// the new one leaves the old one and its files as they were. The new one is made at the provider with a new row
    /// id as its idempotency key and the owner's settings as they are now; then one short transaction takes the old row
    /// out of use (due now), stores the new token and inserts the new row, running, after checking that the old row is
    /// still live and the bot still owns a sandbox through the same sharing group. When that transaction cannot commit,
    /// what the provider made is destroyed and nothing is replaced. Then the old one is destroyed at the provider, or
    /// left to the sweep when it cannot be. A bot with no sandbox gets its first one. With <paramref name="only"/>, the
    /// live one must be that sandbox, or nothing is done; <paramref name="begin"/> is called once that is checked.
    /// </summary>
    public async Task Rebuild(
        SandboxCaller person,
        CancellationToken cancellationToken,
        Guid? only = null,
        Action? begin = null,
        Func<IServiceProvider, Task>? authorize = null)
    {
        await LookingForPower(cancellationToken);
        var target = await Locate(person, null, create: false, cancellationToken, authorize: authorize);

        if (target is null)
        {
            await MakeFirst(person, only, cancellationToken);
            return;
        }

        RefuseWhenMoved(target, only);
        begin?.Invoke();

        if (BeforeRetire is { } beforeRetire)
        {
            await beforeRetire(cancellationToken);
        }

        var replacementId = Guid.CreateVersion7();
        var owner = target.Owner;
        var idle = IdleFor(owner);
        var network = NetworkFor(owner).Normalized();
        var desktop = DesktopFor(owner);
        var size = SizeFor(owner);
        var createdAt = time.GetUtcNow();
        SandboxHandle created;

        try
        {
            created = await provider.Create(
                new SandboxSpec
                {
                    SpaceId = target.SpaceId,
                    SharingGroupId = owner.Id,
                    IdempotencyKey = replacementId,
                    Network = network,
                    EgressToken = EgressTokenFor(replacementId, network),
                    IdleTimeout = idle,
                    Desktop = desktop,
                    Cpu = size?.Cpu,
                    MemoryMb = size?.MemoryMb,
                    Environment = desktop ? DesktopCommands.Environment : new Dictionary<string, string>(),
                },
                cancellationToken);
        }
        catch (SandboxProviderException failure)
        {
            var refused = Refusal(failure, size: size).Message;
            throw new BuiltinToolException(failure.Failure is SandboxFailure.QuotaExceeded
                ? $"{refused} {ResetUnchangedSentence} {ResetAtQuotaSentence}"
                : $"{refused} {ResetUnchangedSentence}");
        }

        if (BeforeRebuildCreate is { } beforeSwap)
        {
            await beforeSwap(cancellationToken);
        }

        try
        {
            await person.Tenant.Transact(
                services => Replace(
                    services, person, target, replacementId, created, network, idle, desktop, createdAt),
                CancellationToken.None);
        }
        catch (Exception failure)
        {
            // Nothing points at what the provider made, so it is destroyed here or nowhere.
            logger.LogWarning(
                "A reset of sandbox {SandboxId} of bot {BotId} could not replace it ({Failure}); the new sandbox is destroyed",
                target.Row.Id,
                owner.Id,
                failure.GetType().Name);
            await DestroyQuietly(created);
            throw new BuiltinToolException(ResetOvertakenSentence);
        }

        logger.LogInformation(
            "Sandbox {SandboxId} of bot {BotId} was replaced by sandbox {ReplacementId}", target.Row.Id, owner.Id, replacementId);
        ForgetMemos(target.SpaceId, target.Row.Id);
        await DestroyReplaced(person.Tenant, target);
    }

    /// <summary>
    /// Destroys the bot's sandbox now, at the provider and in Drover: its files are gone and its token deleted. The next
    /// use makes a new one. False when it has none. With <paramref name="only"/>, it is that sandbox or nothing is
    /// done; <paramref name="begin"/> is called once that is checked, just before the provider is asked.
    /// </summary>
    public async Task<bool> TurnOff(
        SandboxCaller person,
        CancellationToken cancellationToken,
        Guid? only = null,
        Action? begin = null,
        Func<IServiceProvider, Task>? authorize = null)
    {
        await LookingForPower(cancellationToken);
        var located = await Locate(person, null, create: false, cancellationToken, authorize: authorize);
        RefuseWhenGone(located, only);

        if (located is not { } target)
        {
            return false;
        }

        RefuseWhenMoved(target, only);
        begin?.Invoke();

        if (target is { Token: { } token, Row.ProviderSandboxId.Length: > 0 })
        {
            try
            {
                await provider.Destroy(new SandboxHandle(target.Row.ProviderSandboxId, target.SpaceId, target.Owner.Id, token), cancellationToken);
            }
            catch (SandboxProviderException failure) when (failure.Failure is not SandboxFailure.NotFound)
            {
                throw Refusal(failure);
            }
        }

        await Retire(person.Tenant, target.Row.Id, cancellationToken);
        logger.LogInformation("A person turned off sandbox {SandboxId} of bot {BotId}", target.Row.Id, target.Owner.Id);
        return true;
    }

    /// <summary>
    /// A reset of a bot with no live sandbox: its first one, made as any first use makes it. With
    /// <paramref name="only"/>, one that went live since none was found is a different sandbox, so nothing is done.
    /// </summary>
    private async Task MakeFirst(SandboxCaller person, Guid? only, CancellationToken cancellationToken)
    {
        if (only is { } meant && meant != Guid.Empty)
        {
            throw new BuiltinToolException(MovedSentence);
        }

        var fresh = await Locate(person, null, create: true, cancellationToken) ?? throw MadeSandboxMissing();

        if (!fresh.Inserted && only is not null)
        {
            throw new BuiltinToolException(MovedSentence);
        }

        var lease = await PrepareLocated(person, fresh, null, screen: false, bound: true, cancellationToken);
        await StartScreenQuietly(person, lease, cancellationToken);
        await Finish(person, lease, readsSandbox: false, cancellationToken);
    }

    /// <summary>
    /// The swap of a reset, in one transaction: the old row, locked, must still be live, and the bot must still have a
    /// sandbox through the same owner. The old row is taken out of use first, due now, so the one live row per owner
    /// holds at every statement; then the new token goes into the vault and the new row is added, running. Throws when
    /// any of it cannot be done, and the transaction stores nothing.
    /// </summary>
    private async Task Replace(
        IServiceProvider services,
        SandboxCaller person,
        SandboxTarget target,
        Guid replacementId,
        SandboxHandle created,
        NetworkPolicy network,
        TimeSpan idle,
        bool desktop,
        DateTimeOffset createdAt)
    {
        var bots = services.GetRequiredService<BotRepository>();
        await services.GetRequiredService<BotService>().LockSpaceAndTree(CancellationToken.None);
        var bot = await bots.FindBot(person.BotId, CancellationToken.None);
        var owner = bot?.Id == target.Owner.Id ? bot : await bots.FindBot(target.Owner.Id, CancellationToken.None);

        if (bot is null or { Status: BotStatus.Removed } || bot.SandboxPolicy is SandboxPolicy.None
            || SandboxGroups.OwnerOf(bot.Id, await bots.ListSandboxPath(bot.Id, CancellationToken.None)) != target.Owner.Id
            || owner is null or { Status: BotStatus.Removed } or { SandboxPolicy: SandboxPolicy.None }
            || DesktopFor(owner) != desktop)
        {
            throw new BuiltinToolException("The bot no longer has this sandbox.");
        }

        var sandboxes = services.GetRequiredService<SandboxRepository>();

        if (await sandboxes.GetSandboxForUpdate(target.Row.Id, CancellationToken.None) is not { } old
            || !await sandboxes.RetireLive(old.Id, time.GetUtcNow(), CancellationToken.None))
        {
            throw new BuiltinToolException("The sandbox was taken out of use by another call.");
        }

        var secretId = await services.GetRequiredService<ISecretVault>()
            .Store(SecretKind.SandboxToken, created.AccessToken, null, CancellationToken.None);
        sandboxes.Add(new Sandbox
        {
            Id = replacementId,
            OwnerBotId = owner.Id,
            Policy = owner.SandboxPolicy,
            Provider = provider.Kind,
            ProviderSandboxId = created.ProviderSandboxId,
            State = SandboxState.Running,
            AccessSecretId = secretId,
            LastUsedAt = createdAt,
            ExpiresAt = createdAt + idle,
            AppliedNetwork = network,
        });
    }

    /// <summary>
    /// Destroys the sandbox a reset replaced, at the provider, and marks its row destroyed with its token deleted. One
    /// the provider cannot destroy now stays retiring, due, for the sweep. Never thrown: the reset is done.
    /// </summary>
    private async Task DestroyReplaced(RunTenant tenant, SandboxTarget target)
    {
        try
        {
            if (target.Row.ProviderSandboxId.Length > 0)
            {
                using var bound = new CancellationTokenSource(DesktopCommands.ReleaseLimit, time);

                try
                {
                    await provider.Destroy(
                        new SandboxHandle(target.Row.ProviderSandboxId, target.SpaceId, target.Owner.Id, target.Token ?? string.Empty),
                        bound.Token);
                }
                catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.NotFound)
                {
                    logger.LogInformation("Sandbox {SandboxId} replaced by a reset was already gone at the provider", target.Row.Id);
                }
            }

            await Retire(tenant, target.Row.Id, CancellationToken.None);
            logger.LogInformation("Destroyed sandbox {SandboxId} of bot {BotId} after its reset", target.Row.Id, target.Owner.Id);
        }
        catch (Exception failure)
        {
            logger.LogWarning(
                "Sandbox {SandboxId} replaced by a reset could not be destroyed yet; the sweep does it: {Failure}",
                target.Row.Id,
                failure is SandboxProviderException refused ? refused.Failure.ToString() : failure.GetType().Name);
        }
    }

    /// <summary>Destroys a sandbox nothing points at, with no token of the caller's. Never thrown.</summary>
    private async Task DestroyQuietly(SandboxHandle made)
    {
        try
        {
            using var bound = new CancellationTokenSource(DesktopCommands.ReleaseLimit, time);
            await provider.Destroy(made, bound.Token);
        }
        catch (Exception failure)
        {
            logger.LogError(
                "A sandbox a reset made could not be destroyed and is left at the provider: {Failure}",
                failure is SandboxProviderException refused ? refused.Failure.ToString() : failure.GetType().Name);
        }
    }

    #endregion

    #region Finding The Sandbox

    /// <summary>
    /// The sandbox the call means, running, for at least <paramref name="keepAtLeast"/>, made on first use. A sandbox
    /// the provider no longer has is retired and replaced once, and the lease says so, because its files are gone.
    /// </summary>
    private async Task<SandboxLease> Acquire(
        SandboxCaller caller,
        string? environment,
        TimeSpan? keepAtLeast,
        bool screen,
        CancellationToken cancellationToken) =>
        await Prepare(caller, environment, keepAtLeast, screen, create: true, cancellationToken) ?? throw MadeSandboxMissing();

    private async Task<T> UseReady<T>(
        SandboxCaller caller,
        string? environment,
        TimeSpan? keepAtLeast,
        bool screen,
        bool create,
        Func<SandboxLease, Task<T>> work,
        T absent,
        CancellationToken cancellationToken,
        Guid? only = null,
        Func<IServiceProvider, Task>? authorizeRetry = null,
        PowerSample? inputEpoch = null)
    {
        if (await Prepare(
                caller, environment, keepAtLeast, screen, create, cancellationToken, only,
                authorize: inputEpoch is null ? null : authorizeRetry, reuseExtension: true, inputEpoch: inputEpoch)
            is not { } lease)
        {
            return absent;
        }

        try
        {
            return await Work(lease);
        }
        catch (RetryBeforeStartException refusal)
        {
            // The command and screen gates have unwound. Recheck access to the original sandbox before waking it.
            var retry = await Prepare(
                caller with { ClearsPause = false }, environment, keepAtLeast, screen, create: false,
                cancellationToken, only: lease.SandboxId, authorize: authorizeRetry,
                replaceMissing: create && only is null && refusal.Failure is SandboxFailure.NotFound,
                inputEpoch: inputEpoch)
                ?? throw new BuiltinToolException(MovedSentence);

            return await Work(retry);
        }

        async Task<T> Work(SandboxLease ready)
        {
            if (screen)
            {
                await EnsureLeasedDisplay(caller, ready, cancellationToken);
            }

            return await work(ready);
        }
    }

    /// <summary>
    /// As <see cref="Acquire"/>, but when <paramref name="create"/> is false and the owner has no live sandbox, null,
    /// and nothing is made. With <paramref name="only"/>, the live sandbox must be that one, or nothing is done (an
    /// empty id means none was expected), and one the provider lost is not replaced.
    /// </summary>
    private async Task<SandboxLease?> Prepare(
        SandboxCaller caller,
        string? environment,
        TimeSpan? keepAtLeast,
        bool screen,
        bool create,
        CancellationToken cancellationToken,
        Guid? only = null,
        Func<IServiceProvider, Task>? authorize = null,
        bool reuseExtension = false,
        bool replaceMissing = false,
        PowerSample? inputEpoch = null)
    {
        if (await Locate(
                caller, environment, create, cancellationToken, authorize: inputEpoch is null ? authorize : null)
            is not { } target)
        {
            return null;
        }

        RefuseWhenMoved(target, only);
        var lease = await PrepareLocated(
            caller,
            target,
            keepAtLeast,
            screen,
            bound: only is not null && !replaceMissing,
            cancellationToken,
            environment,
            reuseExtension,
            inputEpoch,
            authorize);

        // A screen action starts the screen itself, and refuses in words when it cannot.
        if (!screen)
        {
            await StartScreenQuietly(caller, lease, cancellationToken);
        }

        return lease;
    }

    /// <summary>
    /// The located sandbox running and ready. One the provider lost is retired and, unless <paramref name="bound"/>
    /// to that one sandbox, replaced once.
    /// </summary>
    private async Task<SandboxLease> PrepareLocated(
        SandboxCaller caller,
        SandboxTarget target,
        TimeSpan? keepAtLeast,
        bool screen,
        bool bound,
        CancellationToken cancellationToken,
        string? environment = null,
        bool reuseExtension = false,
        PowerSample? inputEpoch = null,
        Func<IServiceProvider, Task>? authorize = null)
    {
        if (screen && !DesktopFor(target.Owner))
        {
            throw NoScreen(target.Owner);
        }

        var idle = IdleFor(target.Owner);
        var keepFor = KeepFor(keepAtLeast, idle);
        // A sandbox another provider made was replaced while it was located: its files are gone too.
        var newSandbox = target.Replaced;

        if (reuseExtension && keepFor == idle
            && ReuseExtension(target, keepFor, keepAtLeast, time.GetUtcNow()) is { } extended)
        {
            await DestroyRetired(caller.Tenant, target, cancellationToken);
            var appliedBefore = await ApplyNetwork(
                caller, target.Row.Id, extended.Handle, resumedAt: null, keepFor: null, resumedPaused: false,
                cancellationToken);
            return new SandboxLease(
                target.Row.Id, extended.Handle, appliedBefore, idle, keepFor, newSandbox, extended.Deadline,
                ReusedExtension: true, Screen: DesktopFor(target.Owner));
        }

        if (inputEpoch is { } epoch)
        {
            // A rejected input must not wake a sandbox that a power control just paused.
            return await Holds.PrepareInput(
                target.SpaceId, target.Row.Id, epoch,
                () => Prepare(caller, environment, keepAtLeast, screen, create: false, cancellationToken,
                    only: target.Row.Id, authorize: authorize),
                cancellationToken) ?? throw new BuiltinToolException(MovedSentence);
        }

        await DestroyRetired(caller.Tenant, target, cancellationToken);
        var resumedAt = time.GetUtcNow();
        var resumeStarted = time.GetTimestamp();
        if (await ResumeKept(caller, target, keepFor, resumedAt, cancellationToken) is not { } handle)
        {
            await Retire(caller.Tenant, target.Row.Id, cancellationToken);

            if (bound)
            {
                throw new BuiltinToolException(MovedSentence);
            }

            target = await Locate(caller, environment, create: true, cancellationToken) ?? throw MadeSandboxMissing();
            idle = IdleFor(target.Owner);
            keepFor = KeepFor(keepAtLeast, idle);
            resumedAt = time.GetUtcNow();
            resumeStarted = time.GetTimestamp();
            handle = await ResumeKept(caller, target, keepFor, resumedAt, cancellationToken)
                ?? throw new BuiltinToolException("The sandbox provider lost the sandbox again right after it was made. Try again later.");
            newSandbox = true;
        }

        if (caller.ClearsPause)
        {
            // The provider has the sandbox running again for a person: their pause, if they made one, is over.
            await caller.Tenant.Transact(
                services => services.GetRequiredService<SandboxRepository>().EndPersonsPause(target.Row.Id, cancellationToken),
                cancellationToken);
        }

        NetworkPolicy applied;
        var keptUntil = resumedAt + keepFor;
        var resumedPaused = handle.WasPaused || target.Row.State is SandboxState.Paused;
        if (resumedPaused)
        {
            ForgetMemos(target.SpaceId, target.Row.Id);
        }

        try
        {
            applied = await ApplyNetwork(
                caller,
                target.Row.Id,
                handle,
                resumedAt,
                keepFor,
                resumedPaused,
                cancellationToken);
        }
        catch (Exception) when (keepFor > idle)
        {
            // The resume kept the sandbox up past its idle time for a use that now does not happen.
            await GiveBackQuietly(caller, target.Row.Id, handle, idle, keptUntil);
            throw;
        }

        if (keepFor == idle)
        {
            extensions.Remember(
                target.SpaceId, target.Row.Id, new Extension(handle.ProviderSandboxId, keepFor, keptUntil), resumeStarted);
        }

        return new SandboxLease(target.Row.Id, handle, applied, idle, keepFor, newSandbox, keptUntil, Screen: DesktopFor(target.Owner));
    }

    private (SandboxHandle Handle, DateTimeOffset Deadline)? ReuseExtension(
        SandboxTarget target, TimeSpan keepFor, TimeSpan? keepAtLeast, DateTimeOffset now)
    {
        if (target is not
            { Token: { } token, Row: { State: SandboxState.Running, PausedByPersonAt: null, ExpiresAt: { } expires } }
            || !Covers(target.Row, NetworkFor(target.Owner).Normalized(), now)
            || extensions.Find(target.SpaceId, target.Row.Id) is not { } extension
            || extension.ProviderSandboxId != target.Row.ProviderSandboxId || extension.KeptFor < keepFor)
        {
            return null;
        }

        var deadline = expires < extension.Deadline ? expires : extension.Deadline;
        if (deadline < now + keepFor - extensionWindow || deadline < now + keepAtLeast.GetValueOrDefault())
        {
            return null;
        }

        return (new SandboxHandle(target.Row.ProviderSandboxId, target.SpaceId, target.Owner.Id, token), deadline);
    }

    /// <summary>
    /// <see cref="Resume(RunTenant, SandboxTarget, TimeSpan, DateTimeOffset, CancellationToken)"/>, with the time it asks
    /// for recorded on the row first (<see cref="KeepRowUntil"/>), so the row reads running while the use lasts and a
    /// use that ends meanwhile sees that this one needs the sandbox longer. When the provider call fails or is
    /// cancelled, the row's time goes back to what it was, unless another use moved it later meanwhile.
    /// </summary>
    private async Task<SandboxHandle?> ResumeKept(
        SandboxCaller caller,
        SandboxTarget target,
        TimeSpan keepFor,
        DateTimeOffset resumedAt,
        CancellationToken cancellationToken)
    {
        NetworkFor(target.Owner);
        var keptUntil = resumedAt + keepFor;
        var before = await KeepRowUntil(caller, target.Row.Id, keptUntil, cancellationToken);

        try
        {
            return await Resume(caller.Tenant, target, keepFor, resumedAt, cancellationToken);
        }
        catch (Exception)
        {
            await ForgetKeepQuietly(caller, target.Row.Id, before, keptUntil);
            throw;
        }
    }

    /// <summary>
    /// The caller's group or the one it names, the access check, and the owner's live row, in one transaction. With
    /// <paramref name="create"/>, an owner with no live row gets a new one; without, the answer is null.
    /// </summary>
    private async Task<SandboxTarget?> Locate(
        SandboxCaller caller,
        string? environment,
        bool create,
        CancellationToken cancellationToken,
        Guid? owner = null,
        Func<IServiceProvider, Task>? authorize = null,
        bool allowPaused = false)
    {
        SandboxTarget? target;

        try
        {
            target = await caller.Tenant.Transact(
                services => LocateIn(
                    services, caller, environment, create, owner, authorize, allowPaused, cancellationToken),
                cancellationToken);
        }
        catch (Exception raced) when (SandboxRepository.IsAlreadyLive(raced))
        {
            // Another call made the owner's first sandbox row at the same moment. Its row is the one to use.
            logger.LogDebug("Bot {BotId} met another call creating the same sandbox; using that one", caller.BotId);
            target = await caller.Tenant.Transact(
                services => LocateIn(
                    services, caller, environment, create, owner, authorize, allowPaused, cancellationToken),
                cancellationToken);
        }

        // A sandbox another provider made cannot be reached through this one, and its id must never be sent here:
        // this provider may hold a sandbox of its own with that id. It is taken out of use without a provider call,
        // and the owner is located again, so it gets a new sandbox, or none when nothing is to be made. A row still
        // creating holds no provider id and records this provider's kind when its creation finishes.
        if (target is { Inserted: false, Row.State: not SandboxState.Creating } && IsForeign(target.Row.Provider))
        {
            await LeaveAtPreviousProvider(
                caller.Tenant, target.Row.Id, target.Row.Provider, target.Row.ProviderSandboxId, target.Owner.Id, cancellationToken);
            var fresh = await Locate(caller, environment, create, cancellationToken, owner, authorize, allowPaused);
            return fresh is not null
                ? fresh with { Replaced = true }
                : null;
        }

        return target;
    }

    /// <summary>
    /// True while a run of a bot whose sandbox this owner's is waits for a person at its screen. The run rows are shared
    /// space-wide, so every run of every bot in the group sees the hold, whichever conversation asked for it.
    /// </summary>
    private static async Task<bool> IsHeldByAPerson(IServiceProvider services, Guid ownerId, CancellationToken cancellationToken)
    {
        var holders = await services.GetRequiredService<RunRepository>().ListBotsWaitingFor(RunReasons.AwaitingTakeover, cancellationToken);
        var bots = services.GetRequiredService<BotRepository>();

        foreach (var holder in holders)
        {
            if (SandboxGroups.OwnerOf(holder, await bots.ListSandboxPath(holder, cancellationToken)) == ownerId)
            {
                return true;
            }
        }

        return false;
    }

    /// <summary>
    /// With <paramref name="expectedOwner"/>, the caller's sharing group must still be owned by that bot, checked
    /// before any row is made. <paramref name="authorize"/> is the caller's own check that they may still do this,
    /// run first in the same transaction, so the check and the target it resolves are one step and nothing waits
    /// between the target's validation and the provider call.
    /// </summary>
    private async Task<SandboxTarget?> LocateIn(
        IServiceProvider services,
        SandboxCaller caller,
        string? environment,
        bool create,
        Guid? expectedOwner,
        Func<IServiceProvider, Task>? authorize,
        bool allowPaused,
        CancellationToken cancellationToken)
    {
        if (authorize is not null)
        {
            await authorize(services);

            if (AfterPowerAuthorized is { } authorized)
            {
                await authorized(cancellationToken);
            }
        }

        var bots = services.GetRequiredService<BotRepository>();
        var bot = await bots.FindBot(caller.BotId, cancellationToken);

        if (bot is null or { Status: BotStatus.Removed } || bot.SandboxPolicy is SandboxPolicy.None)
        {
            throw new BuiltinToolException("This bot has no sandbox. A person can give it one in the bot's Sandbox settings.");
        }

        var callerOwner = SandboxGroups.OwnerOf(bot.Id, await bots.ListSandboxPath(bot.Id, cancellationToken));
        var owner = string.IsNullOrWhiteSpace(environment)
            ? await FindBot(bots, callerOwner, cancellationToken)
            : await FindNamedOwner(bots, bot, callerOwner, environment, cancellationToken);
        // While a person holds this sandbox's screen no bot uses the sandbox at all: a command or a file could reach
        // the screen, read it, or watch what the person types as well as a computer tool could.
        if (caller.OfARun && await IsHeldByAPerson(services, owner.Id, cancellationToken))
        {
            throw new BuiltinToolException(HeldSentence);
        }

        if (expectedOwner is { } expected && owner.Id != expected)
        {
            throw new BuiltinToolException(MovedSentence);
        }

        var sandboxes = services.GetRequiredService<SandboxRepository>();
        var row = await sandboxes.FindLiveForOwner(owner.Id, cancellationToken);
        var inserted = row is null;

        if (!allowPaused && !caller.ClearsPause && row is { PausedByPersonAt: not null })
        {
            throw new BuiltinToolException(PausedByPersonSentence);
        }

        if (row is null && !create)
        {
            return null;
        }

        if (row is null)
        {
            row = new Sandbox
            {
                OwnerBotId = owner.Id,
                Policy = owner.SandboxPolicy,
                Provider = provider.Kind,
                ProviderSandboxId = string.Empty,
                State = SandboxState.Creating,
            };
            sandboxes.Add(row);
        }

        var vault = services.GetRequiredService<ISecretVault>();
        var token = row.AccessSecretId is { } secretId ? await vault.Reveal(secretId, cancellationToken) : null;
        List<RetiredSandbox> retired = [];

        foreach (var due in await sandboxes.ListDueForOwner(owner.Id, time.GetUtcNow(), cancellationToken))
        {
            var retiredToken = due.AccessSecretId is { } dueSecretId ? await vault.Reveal(dueSecretId, cancellationToken) : null;
            retired.Add(new RetiredSandbox(due.Id, due.Provider, due.ProviderSandboxId, retiredToken));
        }

        return new SandboxTarget(caller.Tenant.SpaceId, owner, row, token, retired, inserted);
    }

    /// <summary>The owner of the sandbox another bot's handle names, when the caller may work in it.</summary>
    private static async Task<Bot> FindNamedOwner(BotRepository bots, Bot caller, Guid callerOwner, string environment, CancellationToken cancellationToken)
    {
        var handle = environment.Trim().TrimStart('@');
        var named = await bots.FindBotByHandle(handle, cancellationToken)
            ?? throw new BuiltinToolException($"There is no bot @{handle} in this space.");
        var ownerId = SandboxGroups.OwnerOf(named.Id, await bots.ListSandboxPath(named.Id, cancellationToken));
        var owner = await FindBot(bots, ownerId, cancellationToken);
        var shares = owner.SandboxPolicy is SandboxPolicy.Named ? await bots.ListSandboxShares(owner.Id, cancellationToken) : [];

        return SandboxGroups.MayEnter(caller.Id, callerOwner, owner.Id, owner.SandboxPolicy, shares)
            ? owner
            : throw new BuiltinToolException($"This bot may not work in the sandbox of @{handle}. Only bots that share it can.");
    }

    private static async Task<Bot> FindBot(BotRepository bots, Guid botId, CancellationToken cancellationToken) =>
        await bots.FindBot(botId, cancellationToken) is { Status: not BotStatus.Removed } bot
            ? bot
            : throw new BuiltinToolException("The bot that owns this sandbox is gone.");

    #endregion

    #region Provider Lifecycle

    /// <summary>
    /// A handle to the target's sandbox, running for <paramref name="keepFor"/>: created on first use, resumed (or kept)
    /// otherwise. Null when the provider no longer has the sandbox.
    /// </summary>
    private async Task<SandboxHandle?> Resume(
        RunTenant tenant,
        SandboxTarget target,
        TimeSpan keepFor,
        DateTimeOffset keptFrom,
        CancellationToken cancellationToken)
    {
        if (target.Token is null || target.Row.State is SandboxState.Creating)
        {
            return await Create(tenant, target, keepFor, keptFrom, cancellationToken);
        }

        var stored = new SandboxHandle(target.Row.ProviderSandboxId, target.SpaceId, target.Owner.Id, target.Token);
        SandboxHandle resumed;

        try
        {
            // Resuming a running sandbox only keeps it for longer, so this one call covers both. The provider pauses a
            // sandbox on its own once its time runs out, so the row cannot say which one it is.
            resumed = await provider.Resume(stored, keepFor, cancellationToken);
        }
        catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.NotFound)
        {
            logger.LogInformation("Sandbox {SandboxId} of bot {BotId} is gone at the provider; it is replaced", target.Row.Id, target.Owner.Id);
            return null;
        }
        catch (SandboxProviderException failure)
        {
            throw Refusal(failure);
        }

        if (resumed.AccessToken != stored.AccessToken)
        {
            await tenant.Transact(
                services => services.GetRequiredService<ISecretVault>().Replace(target.Row.AccessSecretId!.Value, resumed.AccessToken, cancellationToken),
                cancellationToken);
        }

        return resumed;
    }

    /// <summary>
    /// Creates the provider sandbox for a new row. The row's id is the idempotency key, so a retry after a failure, or
    /// two calls that met on the same new row, make one sandbox. The token goes into the vault as a space secret.
    /// The network lock is held for the check, the create and the recording of the rules, so two calls that meet on
    /// the same row take turns: the one that does not create adopts the sandbox the other made, and the rules the row
    /// records are only ever what their creator wrote for it. The row's pause time is counted from
    /// <paramref name="keptFrom"/>, the moment the lease counts from, so the lease can tell its own time from a
    /// longer time another use asked for.
    /// </summary>
    private async Task<SandboxHandle> Create(
        RunTenant tenant,
        SandboxTarget target,
        TimeSpan keepFor,
        DateTimeOffset keptFrom,
        CancellationToken cancellationToken)
    {
        var targetRowId = target.Row.Id;
        await using var gate = await TakeNetworkLock(tenant.SpaceId, targetRowId, cancellationToken);

        var (row, owningBot) = await tenant.Transact(
            async services =>
            {
                var found = await services.GetRequiredService<SandboxRepository>()
                    .GetSandboxForUpdate(targetRowId, cancellationToken)
                    ?? throw new BuiltinToolException("The sandbox was removed while it was being made. Try again.");
                var owner = await services.GetRequiredService<BotRepository>()
                    .FindBot(target.Owner.Id, cancellationToken);
                return (found, owner);
            },
            cancellationToken);

        var bot = owningBot ?? throw new BuiltinToolException("The bot that owns this sandbox is gone.");

        if (row.ProviderSandboxId.Length > 0 && row.AccessSecretId is { } existingSecret)
        {
            // Another call made the sandbox while this one waited for the lock. Adopt it without creating a second:
            // the rules are read fresh and re-applied by the caller, so nothing decided here can go stale.
            var adopted = await tenant.Transact(
                services => services.GetRequiredService<ISecretVault>().Reveal(existingSecret, cancellationToken),
                cancellationToken);
            return new SandboxHandle(row.ProviderSandboxId, row.SpaceId, bot.Id, adopted);
        }

        var network = NetworkFor(bot).Normalized();
        var desktop = DesktopFor(bot);
        var size = SizeFor(bot);
        SandboxHandle created;

        try
        {
            created = await provider.Create(
                new SandboxSpec
                {
                    SpaceId = target.SpaceId,
                    SharingGroupId = bot.Id,
                    IdempotencyKey = targetRowId,
                    Network = network,
                    EgressToken = EgressTokenFor(targetRowId, network),
                    IdleTimeout = keepFor,
                    Desktop = desktop,
                    Cpu = size?.Cpu,
                    MemoryMb = size?.MemoryMb,
                    Environment = desktop ? DesktopCommands.Environment : new Dictionary<string, string>(),
                },
                cancellationToken);
        }
        catch (SandboxProviderException failure)
        {
            throw Refusal(failure, size: size);
        }

        await tenant.Transact(
            async services =>
            {
                await services.GetRequiredService<BotService>().LockSpaceAndTree(CancellationToken.None);
                var bots = services.GetRequiredService<BotRepository>();
                var owner = await bots.FindBot(bot.Id, CancellationToken.None);
                var stillOwns = owner is { Status: not BotStatus.Removed }
                    && SandboxGroups.StillOwns(owner.Id, owner.SandboxPolicy,
                        await bots.ListSandboxPath(owner.Id, CancellationToken.None));

                var fresh = await services.GetRequiredService<SandboxRepository>()
                    .GetSandboxForUpdate(targetRowId, CancellationToken.None)
                    ?? throw new BuiltinToolException("The sandbox was removed while it was being made.");
                var vault = services.GetRequiredService<ISecretVault>();

                if (fresh.AccessSecretId is { } secretId)
                {
                    await vault.Replace(secretId, created.AccessToken, CancellationToken.None);
                }
                else
                {
                    fresh.AccessSecretId = await vault.Store(
                        SecretKind.SandboxToken, created.AccessToken, null, CancellationToken.None);
                }

                fresh.Provider = provider.Kind;
                fresh.ProviderSandboxId = created.ProviderSandboxId;
                fresh.ExpiresAt = keptFrom + keepFor;

                // A policy save can miss a first row inserted while the save is still in progress.
                // Keep the provider's id and token on retired rows so the sweep can pause and destroy them.
                if (fresh.State is SandboxState.Creating && !stillOwns)
                {
                    fresh.State = SandboxState.Retiring;
                    fresh.RetireAfter = time.GetUtcNow()
                        + services.GetRequiredService<PolicyService>().SandboxRetention();
                }
                else if (fresh.State is SandboxState.Creating)
                {
                    fresh.State = SandboxState.Running;
                }
                else if (fresh.State is SandboxState.Destroyed)
                {
                    fresh.State = SandboxState.Retiring;
                    fresh.RetireAfter = time.GetUtcNow();
                }

                // A row this call did not insert may be the remnant of a crashed attempt whose provider sandbox this
                // call's idempotency key returned, with rules nobody here knows. The rules stay unknown and the next
                // apply sets them either way, so a stale claim is never recorded.
                if (target.Inserted)
                {
                    fresh.AppliedNetwork = network;
                }
            },
            CancellationToken.None);

        logger.LogInformation(
            "Created sandbox {SandboxId} for bot {BotId} at {Provider}", target.Row.Id, bot.Id, provider.Kind);
        return created;
    }

    private Task LookingForPower(CancellationToken cancellationToken) =>
        BeforePowerLookup?.Invoke(cancellationToken) ?? Task.CompletedTask;

    /// <summary>
    /// A power control that was made ready for one sandbox finds none now: the bot's sandbox changed, so nothing is
    /// done. An empty id means none was found to gate, which is still none.
    /// </summary>
    private static void RefuseWhenGone(SandboxTarget? target, Guid? only)
    {
        if (target is null && only is { } meant && meant != Guid.Empty)
        {
            throw new BuiltinToolException(MovedSentence);
        }
    }

    /// <summary>
    /// A power control that was made ready for one sandbox does not act on another: if the bot's sandbox is not the one
    /// that was meant, nothing is done. The check is on the row the control is about to act on, not a separate lookup.
    /// An empty id means that none was found to gate, so finding one now is also a change.
    /// </summary>
    private static void RefuseWhenMoved(SandboxTarget target, Guid? only)
    {
        if (only is { } meant && target.Row.Id != meant)
        {
            throw new BuiltinToolException(MovedSentence);
        }
    }

    /// <summary>
    /// Marks a sandbox the provider no longer has as destroyed and forgets its token. False when it was already
    /// destroyed, or is not there.
    /// </summary>
    private async Task<bool> Retire(RunTenant tenant, Guid sandboxId, CancellationToken cancellationToken)
    {
        ForgetMemos(tenant.SpaceId, sandboxId);
        return await tenant.Transact(
            async services =>
            {
                if (await services.GetRequiredService<SandboxRepository>().GetSandboxForUpdate(sandboxId, cancellationToken) is not { } row)
                {
                    return false;
                }

                if (row.AccessSecretId is { } secretId)
                {
                    await services.GetRequiredService<ISecretVault>().Delete(secretId, cancellationToken);
                    row.AccessSecretId = null;
                }

                var changed = row.State is not SandboxState.Destroyed;
                row.State = SandboxState.Destroyed;
                return changed;
            },
            cancellationToken);
    }

    private void ForgetMemos(Guid spaceId, Guid sandboxId)
    {
        extensions.Forget(spaceId, sandboxId);
        displays.Forget(spaceId, sandboxId);
        screensStarted.Forget(spaceId, sandboxId);
    }

    /// <summary>
    /// Marks a sandbox another provider made as destroyed and forgets its token, without asking any provider, and
    /// counts it for the status page: the previous provider may still hold it, and this server cannot reach it.
    /// </summary>
    private async Task LeaveAtPreviousProvider(
        RunTenant tenant,
        Guid sandboxId,
        string kind,
        string providerSandboxId,
        Guid ownerId,
        CancellationToken cancellationToken)
    {
        // A row that never got a provider id, such as an interrupted creation, left nothing at any provider.
        if (!await Retire(tenant, sandboxId, cancellationToken) || providerSandboxId.Length == 0)
        {
            return;
        }

        availability.CountLeftAtPreviousProvider();
        logger.LogWarning(
            "Sandbox {SandboxId} of bot {BotId} was made by provider {Kind}, which this server no longer uses; it was taken out of use",
            sandboxId,
            ownerId,
            kind);
    }

    /// <summary>Whether another provider made this sandbox. Its id means nothing to this server's provider.</summary>
    private bool IsForeign(string kind) => !string.Equals(kind, provider.Kind, StringComparison.Ordinal);

    /// <summary>
    /// Destroys the owner's sandboxes that were taken out of use and are due, such as the one a bot had before its
    /// Desktop setting changed. One the provider cannot destroy now is tried again on the next use.
    /// </summary>
    private async Task DestroyRetired(RunTenant tenant, SandboxTarget target, CancellationToken cancellationToken)
    {
        foreach (var retired in target.Retired)
        {
            if (IsForeign(retired.Provider))
            {
                await LeaveAtPreviousProvider(
                    tenant, retired.Id, retired.Provider, retired.ProviderSandboxId, target.Owner.Id, cancellationToken);
                continue;
            }

            if (retired.ProviderSandboxId.Length > 0)
            {
                try
                {
                    await provider.Destroy(
                        new SandboxHandle(retired.ProviderSandboxId, target.SpaceId, target.Owner.Id, retired.Token ?? string.Empty),
                        cancellationToken);
                }
                catch (SandboxProviderException failure)
                {
                    logger.LogWarning("Retired sandbox {SandboxId} could not be destroyed yet: {Failure}", retired.Id, failure.Failure);
                    continue;
                }
            }

            await Retire(tenant, retired.Id, cancellationToken);
            logger.LogInformation("Destroyed retired sandbox {SandboxId} of bot {BotId}", retired.Id, target.Owner.Id);
        }
    }

    /// <summary>
    /// Makes sure the rules the owner's bot asks for now are in force at the provider before the operation runs, and
    /// returns them so the lease records what is actually in force. The rules come from the bot's row read inside the
    /// network lock, never from a snapshot taken earlier, so a change that landed while the caller waited is the one
    /// that is applied. When the row records them as set, and the sandbox is running and not past its time, nothing is
    /// locked and the provider is not called. Otherwise the lock is taken and the row read again inside it: a call that
    /// waited and finds them applied returns without calling the provider. A row that no longer records them has them
    /// cleared before the provider is called, and set again after it returns, so a failure or a crash between the two
    /// leaves the row saying the rules are unknown and the next use applies them again.
    /// </summary>
    /// <returns>The rules that are in force, as far as the caller can tell.</returns>
    private async Task<NetworkPolicy> ApplyNetwork(
        SandboxCaller caller,
        Guid sandboxId,
        SandboxHandle handle,
        DateTimeOffset? resumedAt,
        TimeSpan? keepFor,
        bool resumedPaused,
        CancellationToken cancellationToken)
    {
        var (current, wanted) = await ReadNetworkState(caller, sandboxId, cancellationToken);

        if (!resumedPaused && wanted is not null && Covers(current, wanted, time.GetUtcNow())
            && (caller.ClearsPause || current is { PausedByPersonAt: null }))
        {
            return wanted;
        }

        await using var gate = await TakeNetworkLock(caller.Tenant.SpaceId, sandboxId, cancellationToken);
        var applying = await caller.Tenant.Transact<(bool Apply, NetworkPolicy? Rules)>(
            async services =>
            {
                var sandboxes = services.GetRequiredService<SandboxRepository>();
                var row = await sandboxes.GetSandboxForUpdate(sandboxId, cancellationToken)
                    ?? throw new BuiltinToolException(
                        "The sandbox was removed while its network rules were being set. Try again.");

                if (!caller.ClearsPause && row.PausedByPersonAt is not null)
                {
                    return (false, null);
                }

                var owner = await services.GetRequiredService<BotRepository>()
                    .FindBot(row.OwnerBotId, cancellationToken)
                    ?? throw new BuiltinToolException("The bot that owns this sandbox is gone.");
                var fresh = NetworkFor(owner).Normalized();

                if (!resumedPaused && Covers(row, fresh, time.GetUtcNow()))
                {
                    return (Apply: false, Rules: fresh);
                }

                row.AppliedNetwork = null;
                return (Apply: true, Rules: fresh);
            },
            cancellationToken);

        if (applying.Rules is not { } rules)
        {
            await RestorePause(sandboxId, handle);
            throw new BuiltinToolException(PausedByPersonSentence);
        }

        if (!applying.Apply)
        {
            return rules;
        }

        try
        {
            await provider.SetNetworkPolicy(handle, rules, EgressTokenFor(sandboxId, rules), cancellationToken);
        }
        catch (SandboxProviderException failure)
        {
            throw Refusal(failure);
        }

        // A provider may make the sandbox again to change its rules, ending its programs, the screen among them.
        displays.Forget(handle.SpaceId, sandboxId);
        screensStarted.Forget(handle.SpaceId, sandboxId);

        await caller.Tenant.Transact(
            async services =>
            {
                if (await services.GetRequiredService<SandboxRepository>()
                    .GetSandboxForUpdate(sandboxId, cancellationToken) is { } row)
                {
                    AdvanceAfterApply(row, resumedAt, keepFor, resumedPaused);
                    row.AppliedNetwork = rules;
                }
                else
                {
                    logger.LogWarning(
                        "Sandbox {SandboxId} went away before its rules were recorded; they are set on its next use",
                        sandboxId);
                }
            },
            cancellationToken);

        return rules;
    }

    /// <summary>
    /// The credential the sandbox presents to Drover's egress proxy: issued whenever the provider locks egress and the
    /// network is not off, whether or not the bot has a secret to broker, because the proxy is then the only way out.
    /// </summary>
    private string? EgressTokenFor(Guid sandboxId, NetworkPolicy network) =>
        provider.Capabilities.CanLockEgress && network.Access is not NetworkAccess.Off
            ? (egress ?? throw new BuiltinToolException("This server's sandbox network needs its egress proxy, which is not set up.")).Issue(sandboxId)
            : null;

    private async Task RestorePause(Guid sandboxId, SandboxHandle handle)
    {
        ForgetMemos(handle.SpaceId, sandboxId);
        try
        {
            using var bound = new CancellationTokenSource(giveBackBound, time);
            await provider.Pause(handle, bound.Token);
        }
        catch (Exception failure)
        {
            logger.LogWarning(
                "The pause of sandbox {SandboxId} could not be restored after a concurrent resume: {Failure}",
                sandboxId,
                failure is SandboxProviderException refused ? refused.Failure.ToString() : failure.GetType().Name);
        }
    }

    /// <summary>
    /// The row as it reads now, and the rules the owner's bot asks for now, both read in one short transaction.
    /// </summary>
    private async Task<(Sandbox? Row, NetworkPolicy? Wanted)> ReadNetworkState(
        SandboxCaller caller,
        Guid sandboxId,
        CancellationToken cancellationToken) =>
        await caller.Tenant.Transact(
            async services =>
            {
                var row = await services.GetRequiredService<SandboxRepository>()
                    .FindSandbox(sandboxId, cancellationToken);

                if (row is null)
                {
                    return (Row: (Sandbox?)null, Wanted: (NetworkPolicy?)null);
                }

                var owner = await services.GetRequiredService<BotRepository>()
                    .FindBot(row.OwnerBotId, cancellationToken);
                return (Row: row, Wanted: owner is null ? (NetworkPolicy?)null : NetworkFor(owner).Normalized());
            },
            cancellationToken);

    /// <summary>
    /// A row whose rules the provider was just given drops back to running, and its pause time is anchored to the
    /// moment the provider was asked, unless another use recorded a later one. A person's pause and a retired
    /// row keep their state. A paused row only advances when the caller resumed it from a paused state.
    /// </summary>
    private static void AdvanceAfterApply(
        Sandbox row, DateTimeOffset? resumedAt, TimeSpan? keepFor, bool resumedPaused)
    {
        if (row.PausedByPersonAt is not null
            || row.State is SandboxState.Retiring or SandboxState.Destroyed
            || row.State is SandboxState.Paused && !resumedPaused)
        {
            return;
        }

        row.State = SandboxState.Running;

        // Only ever later: another use may have asked for longer while this one waited for the network lock.
        if (resumedAt is { } anchor && keepFor is { } kept && !(row.ExpiresAt >= anchor + kept))
        {
            row.ExpiresAt = anchor + kept;
        }
    }

    /// <summary>
    /// Records a use that succeeded and, for text read from a sandbox that can reach the network, that the run read it.
    /// A caller cancelled before this point gets the cancellation before recording the successful use.
    /// </summary>
    private async Task Finish(
        SandboxCaller caller,
        SandboxLease lease,
        bool readsSandbox,
        CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        await Release(caller, lease);
        await TaintIfRead(caller, readsSandbox, lease);
    }

    /// <summary>
    /// Runs one use of the leased sandbox and releases the lease however the use ends: done, refused, failed or
    /// cancelled. The release runs after <paramref name="work"/> has let go of any command lock it took.
    /// </summary>
    private async Task<T> Using<T>(SandboxCaller caller, SandboxLease lease, Func<Task<T>> work)
    {
        try
        {
            return await work();
        }
        finally
        {
            await Release(caller, lease);
        }
    }

    private async Task Using(SandboxCaller caller, SandboxLease lease, Func<Task> work)
    {
        try
        {
            await work();
        }
        finally
        {
            await Release(caller, lease);
        }
    }

    /// <summary>
    /// Records the use: the row is running and was used now, and a bot's tool call names the sandbox. A sandbox kept up
    /// longer for a long command or a desktop action goes back to its idle time, unless another use still needs it
    /// (see <see cref="GiveBack"/>). A paused row keeps its recorded deadline. It runs however the use ended,
    /// often in a <c>finally</c> after the caller was cancelled, so it takes no cancellation token: its transaction uses
    /// <see cref="CancellationToken.None"/>, as <see cref="Create"/> does for the same reason, and its provider call has
    /// a short bound of its own. It never throws, because an exception from a <c>finally</c> would replace the one that
    /// ended the use. It holds no transaction across the provider call.
    /// </summary>
    private async Task Release(SandboxCaller caller, SandboxLease lease, bool holdsCommandLock = false)
    {
        // Set when the provider was told the idle time just now; otherwise the provider's deadline is still the one the
        // resume or create that started the operation set, or a later one another use asked for.
        var given = lease.KeptFor > lease.Idle
            ? await GiveBack(caller, lease.SandboxId, lease.Handle, lease.Idle, lease.ProviderDeadline, holdsCommandLock)
            : null;
        var now = time.GetUtcNow();

        try
        {
            await caller.Tenant.Transact(
                async services =>
                {
                    if (await services.GetRequiredService<SandboxRepository>().GetSandboxForUpdate(lease.SandboxId, CancellationToken.None) is { } row)
                    {
                        if (row.State is SandboxState.Destroyed)
                        {
                            row.State = SandboxState.Retiring;
                            row.RetireAfter = now;
                        }
                        else if (row.State is not (SandboxState.Retiring or SandboxState.Paused)
                            && row.PausedByPersonAt is null)
                        {
                            row.State = SandboxState.Running;
                        }

                        row.LastUsedAt = now;
                        if (row.State is not SandboxState.Paused && row.PausedByPersonAt is null)
                        {
                            RecordDeadline(row, given, lease.ProviderDeadline);
                        }
                    }

                    if (caller.Call is { } call)
                    {
                        await services.GetRequiredService<ToolCallRepository>().SetSandbox(call.ToolCallId, lease.SandboxId, CancellationToken.None);
                    }
                },
                CancellationToken.None);
        }
        catch (Exception failure)
        {
            logger.LogWarning("The use of sandbox {SandboxId} was not recorded: {Failure}", lease.SandboxId, failure.GetType().Name);
        }
    }

    /// <summary>
    /// The row's pause time after a use kept until <paramref name="keptUntil"/>. Time given back is recorded only when
    /// no other use asked for longer in the meantime; otherwise the time only moves later.
    /// </summary>
    private static void RecordDeadline(Sandbox row, DateTimeOffset? given, DateTimeOffset keptUntil)
    {
        if (given is { } idleDeadline && !(row.ExpiresAt > keptUntil))
        {
            row.ExpiresAt = idleDeadline;
        }
        else if (!(row.ExpiresAt >= keptUntil))
        {
            row.ExpiresAt = keptUntil;
        }
    }

    /// <summary>
    /// Moves the row's pause time to <paramref name="keptUntil"/> when it says earlier, in one short transaction before
    /// the provider is asked for that time. A retiring row gets the time too, which is what lets the sweep pause a
    /// sandbox a long command keeps up after it was taken out of use. A running row whose time had already run out was
    /// paused by the provider, so its recorded rules are cleared, and they are applied again before the use, as after
    /// any pause. State and last use are left to <see cref="Release(SandboxCaller, SandboxLease, bool)"/>. Returns the
    /// pause time the row had, for <see cref="ForgetKeepQuietly"/>.
    /// </summary>
    private async Task<DateTimeOffset?> KeepRowUntil(SandboxCaller caller, Guid sandboxId, DateTimeOffset keptUntil, CancellationToken cancellationToken) =>
        await caller.Tenant.Transact(
            async services =>
            {
                if (await services.GetRequiredService<SandboxRepository>().GetSandboxForUpdate(sandboxId, cancellationToken) is not { } row
                    || row.State is SandboxState.Destroyed)
                {
                    return null;
                }

                // Read again under the row's lock, right before the provider is asked to resume: a person's pause that
                // committed since the sandbox was located still holds.
                if (!caller.ClearsPause && row.PausedByPersonAt is not null)
                {
                    throw new BuiltinToolException(PausedByPersonSentence);
                }

                var before = row.ExpiresAt;

                if (row.State is SandboxState.Running && !(before > time.GetUtcNow()))
                {
                    row.AppliedNetwork = null;
                }

                if (!(before >= keptUntil))
                {
                    row.ExpiresAt = keptUntil;
                }

                return before;
            },
            cancellationToken);

    /// <summary>
    /// Puts the row's pause time back to <paramref name="before"/> after a resume that did not happen, when it still
    /// says the time this use recorded (to the database's precision). It runs in a <c>catch</c> that rethrows, so a failure is logged, never thrown.
    /// </summary>
    private async Task ForgetKeepQuietly(SandboxCaller caller, Guid sandboxId, DateTimeOffset? before, DateTimeOffset keptUntil)
    {
        try
        {
            await caller.Tenant.Transact(
                async services =>
                {
                    if (await services.GetRequiredService<SandboxRepository>().GetSandboxForUpdate(sandboxId, CancellationToken.None) is { } row
                        && row.ExpiresAt is { } recorded
                        && recorded <= keptUntil
                        && recorded > keptUntil - TimeSpan.FromMilliseconds(1)
                        && !(before >= recorded))
                    {
                        row.ExpiresAt = before;
                    }
                },
                CancellationToken.None);
        }
        catch (Exception failure)
        {
            logger.LogWarning("The pause time of sandbox {SandboxId} was not put back: {Failure}", sandboxId, failure.GetType().Name);
        }
    }

    /// <summary>
    /// Puts a person's pause back to what it was after the provider refused to pause, when the row still says this
    /// pause. It runs in a <c>catch</c> that rethrows, so a failure is logged, never thrown.
    /// </summary>
    private async Task ForgetPauseQuietly(SandboxCaller person, Guid sandboxId, DateTimeOffset pausedAt, DateTimeOffset? before)
    {
        try
        {
            await person.Tenant.Transact(
                async services =>
                {
                    if (await services.GetRequiredService<SandboxRepository>().GetSandboxForUpdate(sandboxId, CancellationToken.None) is { } row
                        && row.PausedByPersonAt is { } recorded
                        && recorded <= pausedAt
                        && recorded > pausedAt - TimeSpan.FromMilliseconds(1))
                    {
                        row.PausedByPersonAt = before;
                    }
                },
                CancellationToken.None);
        }
        catch (Exception failure)
        {
            logger.LogWarning("The pause of sandbox {SandboxId} that the provider refused was not taken back: {Failure}", sandboxId, failure.GetType().Name);
        }
    }

    /// <summary>
    /// Asks the provider to keep the sandbox for its idle time only, giving back what a long command or a desktop
    /// action asked for, but only when no other use can still need the longer time: the sandbox's command lock must
    /// be free with nobody waiting for it, taken without waiting and held across the provider call (or, when the caller
    /// already holds it, nobody else may wait for it), and no other use may have recorded a later pause time than
    /// <paramref name="keptUntil"/>. A use refused before it held the lock,
    /// or cancelled while it waited, so leaves a running command's time alone. The whole of it is bounded by
    /// <see cref="giveBackBound"/>. Returns the provider's new deadline, or null when nothing was given back or the
    /// provider could not be told, which is logged and never thrown.
    /// </summary>
    private async Task<DateTimeOffset?> GiveBack(
        SandboxCaller caller,
        Guid sandboxId,
        SandboxHandle handle,
        TimeSpan idle,
        DateTimeOffset keptUntil,
        bool holdsCommandLock = false)
    {
        using var bound = new CancellationTokenSource(giveBackBound, time);

        try
        {
            await using var gate = holdsCommandLock ? null : await commandLocks.HoldIfIdle(caller.Tenant.SpaceId, sandboxId, bound.Token);
            var alone = holdsCommandLock ? !commandLocks.OthersWaitFor(sandboxId) : gate is not null;

            if (!alone || !await CanGiveBack(caller, sandboxId, keptUntil, bound.Token))
            {
                logger.LogDebug("Sandbox {SandboxId} is paused or keeps its longer time for another use", sandboxId);
                return null;
            }

            var keepAliveAt = time.GetUtcNow();
            extensions.Forget(handle.SpaceId, sandboxId);
            await provider.KeepAlive(handle, idle, bound.Token);
            return keepAliveAt + idle;
        }
        catch (SandboxProviderException failure)
        {
            logger.LogWarning("Sandbox {SandboxId} stays up for the time its use asked for: {Failure}", sandboxId, failure.Failure);
        }
        catch (Exception failure)
        {
            logger.LogWarning("Sandbox {SandboxId} stays up for the time its use asked for: {Failure}", sandboxId, failure.GetType().Name);
        }

        return null;
    }

    /// <summary>
    /// <see cref="GiveBack"/> for a use that ends before it begins, with the row's pause time set to match. It runs in
    /// a <c>catch</c> that rethrows, so a failure is logged, never thrown.
    /// </summary>
    private async Task GiveBackQuietly(SandboxCaller caller, Guid sandboxId, SandboxHandle handle, TimeSpan idle, DateTimeOffset keptUntil)
    {
        if (await GiveBack(caller, sandboxId, handle, idle, keptUntil) is not { } given)
        {
            return;
        }

        try
        {
            await caller.Tenant.Transact(
                async services =>
                {
                    if (await services.GetRequiredService<SandboxRepository>().GetSandboxForUpdate(sandboxId, CancellationToken.None) is { } row)
                    {
                        RecordDeadline(row, given, keptUntil);
                    }
                },
                CancellationToken.None);
        }
        catch (Exception failure)
        {
            logger.LogWarning("The idle time given back to sandbox {SandboxId} was not recorded: {Failure}", sandboxId, failure.GetType().Name);
        }
    }

    /// <summary>
    /// Whether a run's use of the sandbox failed because a person paused it meanwhile. Read after the provider failed,
    /// in its own short transaction; a person's own use is never told this.
    /// </summary>
    private async Task<bool> PausedUnder(SandboxCaller caller, Guid sandboxId)
    {
        if (!caller.OfARun)
        {
            return false;
        }

        try
        {
            return await caller.Tenant.Transact(
                async services => await services.GetRequiredService<SandboxRepository>().FindSandbox(sandboxId, CancellationToken.None)
                    is { PausedByPersonAt: not null },
                CancellationToken.None);
        }
        catch (Exception failure)
        {
            logger.LogWarning("Sandbox {SandboxId} could not be read after a command failed: {Failure}", sandboxId, failure.GetType().Name);
            return false;
        }
    }

    /// <summary>Whether the row is unpaused and no other use needs a later deadline.</summary>
    private static Task<bool> CanGiveBack(
        SandboxCaller caller, Guid sandboxId, DateTimeOffset keptUntil, CancellationToken cancellationToken) =>
        caller.Tenant.Transact(
            async services =>
            {
                var row = await services.GetRequiredService<SandboxRepository>()
                    .FindSandbox(sandboxId, cancellationToken);
                return row is not ({ State: SandboxState.Paused } or { PausedByPersonAt: not null })
                    && !(row?.ExpiresAt > keptUntil);
            },
            cancellationToken);

    /// <summary>
    /// Records on the run that it read text from a sandbox that can reach the network. The record changes no grant. A
    /// person reading their bot's sandbox is in no run, so there is nothing to record.
    /// </summary>
    private async Task TaintIfRead(SandboxCaller caller, bool readsSandbox, SandboxLease lease)
    {
        if (readsSandbox && lease.Network.Access is not NetworkAccess.Off && caller.Call is { } reading)
        {
            await reading.Taint();
        }
    }

    /// <summary>
    /// <see cref="TaintIfRead"/> for a command that failed or was stopped after some of its output reached the run.
    /// It runs in a <c>finally</c>, so a failure to record it, as on a run being cancelled, is logged, not thrown.
    /// </summary>
    private async Task TaintQuietly(SandboxCaller caller, SandboxLease lease)
    {
        try
        {
            await TaintIfRead(caller, readsSandbox: true, lease);
        }
        catch (Exception failure)
        {
            logger.LogWarning("Run of a command in sandbox {SandboxId} was not recorded as having read it: {Failure}", lease.SandboxId, failure.GetType().Name);
        }
    }

    /// <summary>
    /// Refuses a bot's write into the sandbox from a conversation not everyone who can reach the sandbox can see, as
    /// the copy of an attached file is refused when its rows are read. The audience is read as it is now, in one short
    /// transaction that closes before the sandbox is touched, so a conversation made private, or a personal space that
    /// gained a member, stops the write from the next call. A person's own controls have no call and never pass through here.
    /// </summary>
    private async Task RefuseWriteFromAClosedConversation(SandboxCaller caller, CancellationToken cancellationToken)
    {
        if (caller.Call is not { ThreadId: { } threadId })
        {
            return;
        }

        var covered = await caller.Tenant.Transact(
            async services =>
            {
                var thread = await services.GetRequiredService<ThreadRepository>().FindThread(threadId, cancellationToken);
                return thread is not null
                    && await FileAbilityReader.AudienceCoversSandbox(
                        caller.Tenant.SpaceId,
                        thread.AudienceUserId,
                        services.GetRequiredService<AccountRepository>(),
                        cancellationToken);
            },
            cancellationToken);

        if (!covered)
        {
            throw new BuiltinToolException(ClosedConversationSentence);
        }

        if (BeforeAcquire is { } pause)
        {
            await pause(cancellationToken);
        }
    }

    /// <summary>
    /// Reads the conversation's audience again under the space's copy fence, after the sandbox is acquired and before
    /// the provider is called. Retirement of every live sandbox holds the same fence until the narrower audience is
    /// committed, so a write that passed the earlier check cannot land on a sandbox acquired after that retirement.
    /// A person's own controls have no call and are not refused here.
    /// </summary>
    private static async Task AuthorizeLiveWrite(SandboxCaller caller, CancellationToken cancellationToken)
    {
        if (caller.Call is not { ThreadId: { } threadId })
        {
            return;
        }

        await caller.Tenant.Transact(
            async services =>
            {
                await services.GetRequiredService<SandboxRepository>().LockCopies(cancellationToken);
                var thread = await services.GetRequiredService<ThreadRepository>().FindThread(threadId, cancellationToken);
                var covered = thread is not null
                    && await FileAbilityReader.AudienceCoversSandbox(
                        caller.Tenant.SpaceId,
                        thread.AudienceUserId,
                        services.GetRequiredService<AccountRepository>(),
                        cancellationToken);

                if (!covered)
                {
                    throw new BuiltinToolException(ClosedConversationSentence);
                }
            },
            cancellationToken);
    }

    /// <summary>
    /// Re-reads who may see <paramref name="fileId"/>, under the space's copy fence, before the provider is called. A
    /// narrowing of that audience holds the same fence until the change is committed, so this either sees the
    /// narrower audience and writes nothing, or copies onto a sandbox that the narrowing then retires.
    /// </summary>
    private static async Task AuthorizeCopy(SandboxCaller caller, SandboxLease lease, Guid fileId, CancellationToken cancellationToken)
    {
        await caller.Tenant.Transact(
            async services =>
            {
                var sandboxes = services.GetRequiredService<SandboxRepository>();
                await sandboxes.LockCopies(cancellationToken);
                var file = await services.GetRequiredService<FileRepository>().FindFile(fileId, cancellationToken);
                var covered = file is not null
                    && await FileAbilityReader.AudienceCoversSandbox(
                        caller.Tenant.SpaceId,
                        file.AudienceUserId,
                        services.GetRequiredService<AccountRepository>(),
                        cancellationToken);

                if (!covered)
                {
                    throw new BuiltinToolException(ClosedConversationSentence);
                }

                if (await sandboxes.GetSandboxForUpdate(lease.SandboxId, cancellationToken) is null)
                {
                    throw new BuiltinToolException("The sandbox was removed while the file was on its way. Try again.");
                }
            },
            cancellationToken);
    }

    /// <summary>
    /// Takes the sandbox's command lock. The wait is bounded and costs no database session; the lock is held on one
    /// session, with no tenant transaction open, until the provider call returns. A write takes the same lock, so it
    /// cannot change the sandbox while a command is admitted. When too many commands hold or
    /// wait for sandboxes, this is refused with a sentence the model or the person can read. For a bot's call, every
    /// mouse button a person still holds on that sandbox's screen is let go of first, under the screen's gate, and the
    /// call is refused if one cannot be: a bot never works on a display with a person's button down.
    /// </summary>
    private async Task<SandboxCommandGate> HoldCommands(SandboxCaller caller, Guid sandboxId, CancellationToken cancellationToken)
    {
        var gate = await TakeCommandLock(caller, sandboxId, cancellationToken);

        try
        {
            await LetGoForBot(caller, sandboxId, cancellationToken);
            return gate;
        }
        catch (Exception)
        {
            await gate.DisposeAsync();
            throw;
        }
    }

    private async Task<SandboxCommandGate> TakeCommandLock(
        SandboxCaller caller,
        Guid sandboxId,
        CancellationToken cancellationToken)
    {
        try
        {
            return await commandLocks.Hold(caller.Tenant.SpaceId, sandboxId, cancellationToken);
        }
        catch (SandboxBusyException busy)
        {
            throw new BuiltinToolException(busy.Message);
        }
    }

    /// <summary>
    /// Takes the sandbox's network lock, for the short time the network rules are read and set. It never waits
    /// behind a command on the same sandbox. When too many hold or wait, the use is refused with a sentence the
    /// person or the model can read, and the rules stay as they are.
    /// </summary>
    private async Task<SandboxCommandGate> TakeNetworkLock(
        Guid spaceId,
        Guid sandboxId,
        CancellationToken cancellationToken)
    {
        try
        {
            return await commandLocks.HoldNetwork(spaceId, sandboxId, cancellationToken);
        }
        catch (SandboxBusyException busy)
        {
            throw new BuiltinToolException(busy.Message);
        }
    }

    /// <summary>
    /// For a bot's call, lets go of every mouse button a person holds on the sandbox's screen, under its gate, and
    /// refuses the call if one cannot be let go of. A person's own use is not held up.
    /// </summary>
    private async Task LetGoForBot(SandboxCaller caller, Guid sandboxId, CancellationToken cancellationToken)
    {
        if (!caller.OfARun || holds is not { } held || !held.IsHeldOn(caller.Tenant.SpaceId, sandboxId))
        {
            return;
        }

        if (!await held.ReleaseAll(caller.Tenant.SpaceId, sandboxId, cancellationToken))
        {
            throw new BuiltinToolException(HeldForBotSentence);
        }
    }

    #endregion

    #region Limits

    /// <summary>
    /// The bot's network setting, unless the deployment forbids it or the provider cannot enforce it. Limits only
    /// narrow, and no other setting stands in: opening more than was asked is unsafe, and closing the network without
    /// saying so breaks the bot's work with no reason shown. So either is a refusal, before the provider is called.
    /// </summary>
    private NetworkPolicy NetworkFor(Bot owner)
    {
        var access = owner.SandboxSettings.Network;

        if (access is NetworkAccess.Open && !deployment.Value.Rules.AllowOpenSandboxNetwork)
        {
            throw new BuiltinToolException(
                $"This server does not let a sandbox reach the open internet ({nameof(DeploymentPolicy.AllowOpenSandboxNetwork)}). In the bot's Sandbox settings, choose Off or Named hosts.");
        }

        if (!provider.Capabilities.Networks.Contains(access))
        {
            throw new BuiltinToolException(
                "This server's sandbox provider cannot do this bot's network setting, so the sandbox was not used. In the bot's Sandbox settings, choose one it offers.");
        }

        return owner.SandboxSettings.ToNetworkPolicy();
    }

    /// <summary>
    /// Whether the owner's sandbox has a screen: the bot's Desktop setting, where the deployment allows one and the
    /// provider has one. Neither is a refusal here, so a bot saved with Desktop on before either changed gets a sandbox
    /// without a screen and keeps its commands and files. Only a screen request is refused (<see cref="NoScreen"/>).
    /// </summary>
    private bool DesktopFor(Bot owner) =>
        owner.SandboxSettings.Desktop
        && deployment.Value.Rules.AllowDesktopSandboxes
        && provider.Capabilities.Desktop;

    /// <summary>
    /// The cores and memory to make the owner's sandbox with, or null for the image's own size. The bot's size is
    /// checked again here against the provider and the deployment's ceilings, so a size saved before a ceiling was
    /// lowered gets the image's own size, and memory is never sent to a provider that cannot set it.
    /// </summary>
    private SandboxSizeRequest? SizeFor(Bot owner) =>
        SandboxSizePolicy.Resolve(
            owner.SandboxSettings,
            provider.Capabilities,
            deployment.Value.Rules.MaxSandboxCpu,
            deployment.Value.Rules.MaxSandboxMemoryMb) is { } size && (size.Cpu is not null || size.MemoryMb is not null)
            ? size
            : null;

    /// <summary>Why the owner's sandbox has no screen, in words for a screen request.</summary>
    private BuiltinToolException NoScreen(Bot owner)
    {
        if (!owner.SandboxSettings.Desktop)
        {
            return new("This bot's sandbox has no screen. A person can turn on Desktop in the bot's Sandbox settings.");
        }

        return deployment.Value.Rules.AllowDesktopSandboxes
            ? new("This server's sandbox provider has no sandboxes with a screen.")
            : new($"This server does not offer sandboxes with a screen ({nameof(DeploymentPolicy.AllowDesktopSandboxes)}). In the bot's Sandbox settings, turn Desktop off.");
    }

    /// <summary>The bot's idle time, or 15 minutes, never more than the deployment allows.</summary>
    private TimeSpan IdleFor(Bot owner)
    {
        var most = TimeSpan.FromMinutes(deployment.Value.Rules.MaxSandboxIdleMinutes);
        var asked = owner.SandboxSettings.IdleTimeoutMinutes is { } minutes ? TimeSpan.FromMinutes(minutes) : defaultIdle;
        return asked < most ? asked : most;
    }

    private TimeSpan CommandLimit(TimeSpan? asked)
    {
        var most = TimeSpan.FromSeconds(deployment.Value.Rules.MaxSandboxCommandSeconds);
        var wanted = asked is { } limit && limit > TimeSpan.Zero ? limit : TimeSpan.FromSeconds(DefaultCommandSeconds);
        return wanted < most ? wanted : most;
    }

    #endregion

    #region Private Methods

    private static InvalidOperationException MadeSandboxMissing() => new("A sandbox that may be made is always found.");

    /// <summary>
    /// The provider keeps the sandbox for at least the asked time, and never less than its idle time.
    /// </summary>
    private static TimeSpan KeepFor(TimeSpan? keepAtLeast, TimeSpan idle) =>
        keepAtLeast is { } longer && longer > idle ? longer : idle;

    /// <summary>
    /// Whether the row records <paramref name="wanted"/> as the rules in force, on a sandbox that is running and not
    /// past the time it was kept. Both sides are normalized, so the order and case of the hosts do not matter.
    /// </summary>
    private static bool Covers(Sandbox? row, NetworkPolicy wanted, DateTimeOffset now) =>
        row is { State: SandboxState.Running, ExpiresAt: { } expires, AppliedNetwork: { } applied }
        && expires > now
        && SameRules(applied.Normalized(), wanted);

    private static bool SameRules(NetworkPolicy left, NetworkPolicy right) =>
        left.Access == right.Access
        && left.AllowedHosts.SequenceEqual(right.AllowedHosts, StringComparer.Ordinal);

    /// <summary>The content, or null when it is longer than <paramref name="maxBytes"/>.</summary>
    private static async Task<byte[]?> ReadAtMost(Stream content, int maxBytes, CancellationToken cancellationToken)
    {
        using var copy = new MemoryStream();
        var buffer = new byte[81_920];
        int read;

        while ((read = await content.ReadAsync(buffer, cancellationToken)) > 0)
        {
            if (copy.Length + read > maxBytes)
            {
                return null;
            }

            await copy.WriteAsync(buffer.AsMemory(0, read), cancellationToken);
        }

        return copy.ToArray();
    }

    /// <summary>The bytes as text, scrubbed of the token, or null when they are not UTF-8 text.</summary>
    private static string? ReadText(byte[] bytes, string token) =>
        System.Text.Unicode.Utf8.IsValid(bytes) && !bytes.Contains((byte)0)
            ? CommandTranscript.Scrub(Encoding.UTF8.GetString(bytes), token)
            : null;

    /// <summary>A provider failure in plain words for the model. The provider's own message is never passed on.</summary>
    private BuiltinToolException Refusal(SandboxProviderException failure, string? path = null, SandboxSizeRequest? size = null)
    {
        logger.LogWarning("A sandbox call failed: {Failure}", failure.Failure);
        var wait = SandboxWaits.Words(failure.RetryAfter);

        // A fixed-size image refuses a size at creation. The provider's own words can name templates, so they are not repeated.
        if (size is not null && failure.Failure is SandboxFailure.Rejected or SandboxFailure.NotSupported)
        {
            return new BuiltinToolException(OneSizeSentence);
        }

        return new BuiltinToolException(failure.Failure switch
        {
            SandboxFailure.NotFound when path is not null => $"There is no file or folder at {path} in the sandbox.",
            SandboxFailure.NotFound => "The sandbox is gone at the provider. Try again to start a new one.",
            SandboxFailure.NotRunning => "The sandbox paused before this could run. Try again.",
            SandboxFailure.Conflict => $"The sandbox is starting, pausing or resuming. Try again {wait}.",
            SandboxFailure.Forbidden => "The server's sandbox account is not allowed to do this. Tell the server's operator.",
            SandboxFailure.RateLimited => $"The sandbox provider is limiting requests. Try again {wait}.",
            SandboxFailure.RetryLater => $"The sandbox provider cannot do this right now. Try again {wait}.",
            SandboxFailure.Unauthorized =>
                "The sandbox refused DroverHand's access to it, so nothing was done. Turning the sandbox off and starting a new one clears this. The server's operator can find the details in its log.",
            SandboxFailure.HandleMismatch =>
                "The provider's record of this sandbox does not match this bot, so nothing was done. The server's operator can find the details in its log.",
            SandboxFailure.TooLarge => "That is more than the sandbox accepts.",
            SandboxFailure.QuotaExceeded => "The server's sandbox account is at its limit. Tell the server's operator.",
            SandboxFailure.InvalidKey => "The server's sandbox provider key does not work. Tell the server's operator.",
            SandboxFailure.Rejected => "The sandbox provider refused this request.",
            SandboxFailure.NotSupported => "This server's sandbox provider cannot do that.",
            SandboxFailure.TimedOut => "The sandbox did not answer in time.",
            _ => "The sandbox provider is not available right now. Try again in a moment.",
        });
    }

    #endregion

    #region Nested Types

    /// <summary>The bot whose sandbox a call uses, its row (new and unsaved, or stored), and its token if it has one.</summary>
    /// <summary>
    /// The sandbox a call means; <see cref="Inserted"/> when this lookup made its row, and <see cref="Replaced"/> when
    /// it took a sandbox another provider made out of use first.
    /// </summary>
    private sealed record SandboxTarget(
        Guid SpaceId,
        Bot Owner,
        Sandbox Row,
        string? Token,
        IReadOnlyList<RetiredSandbox> Retired,
        bool Inserted = false,
        bool Replaced = false);

    /// <summary>A sandbox taken out of use and due to be destroyed, with its token if it still has one.</summary>
    private sealed record RetiredSandbox(Guid Id, string Provider, string ProviderSandboxId, string? Token);

    /// <summary>
    /// A sandbox ready for one operation, when the provider's own idle time on it runs out, what to record when the
    /// operation is done, and whether its owner's sandbox has a screen.
    /// </summary>
    private sealed record SandboxLease(
        Guid SandboxId,
        SandboxHandle Handle,
        NetworkPolicy Network,
        TimeSpan Idle,
        TimeSpan KeptFor,
        bool NewSandbox,
        DateTimeOffset ProviderDeadline,
        bool ReusedExtension = false,
        bool Screen = false);

    private readonly record struct Extension(string ProviderSandboxId, TimeSpan KeptFor, DateTimeOffset Deadline);

    private sealed class RetryBeforeStartException(SandboxFailure failure) : Exception
    {
        public SandboxFailure Failure { get; } = failure;
    }

    #endregion
}
