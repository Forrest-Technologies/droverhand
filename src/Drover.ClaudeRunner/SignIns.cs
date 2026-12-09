namespace Drover.ClaudeRunner;

/// <summary>
/// Sign-ins in progress. Starting one makes a new profile and runs the tool's own sign-in in it, which prints the
/// address the person opens and then waits for the code the provider shows them. The code they paste is written to
/// the waiting tool once and never kept, logged or returned. A sign-in nobody finishes in time is ended and its
/// profile removed. A place for a waiting sign-in is taken before anything starts and given back once, when it ends,
/// so the limit holds however many start at once.
/// </summary>
public sealed class SignIns(IOptions<RunnerOptions> options, Profiles profiles, ClaudeCli cli, Installer installer, ILogger<SignIns> logger)
{
    #region Private Fields

    /// <summary>The longest code accepted. The provider's codes are far shorter; this only bounds what is written.</summary>
    public const int LongestCode = 2048;

    private readonly ConcurrentDictionary<string, Pending> pending = new(StringComparer.Ordinal);

    /// <summary>Places taken by sign-ins that are starting or waiting.</summary>
    private int taken;

    #endregion

    #region Public Methods

    /// <summary>Starts a sign-in in a new profile, or says why it could not.</summary>
    public async Task<SignInStart> Start(CancellationToken cancellation)
    {
        switch (installer.Ensure())
        {
            case InstallState.Installing:
                return new SignInStart.Installing();
            case InstallState.Failed:
                return new SignInStart.InstallFailed();
        }

        if (Interlocked.Increment(ref taken) > options.Value.MostSignIns)
        {
            Interlocked.Decrement(ref taken);
            return new SignInStart.Busy();
        }

        var id = Profiles.NewId();
        WorkFolder? work = null;
        Pending? entry = null;

        try
        {
            work = WorkFolder.Create(options.Value.WorkPath);
            profiles.Create(id);
            entry = new Pending(cli.Start(id, ["auth", "login", "--claudeai"], work.Path), work);
        }
        catch (ToolNotStartedException failure)
        {
            logger.LogWarning(failure, "A sign-in could not start the command line tool");
            work?.Dispose();
            profiles.Delete(id);
            Interlocked.Decrement(ref taken);
            return new SignInStart.Failed();
        }

        try
        {
            using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
            limit.CancelAfter(options.Value.CommandTimeout);
            var address = await ReadAddress(entry.Process, limit.Token);

            if (address is null)
            {
                await End(id, entry, removeProfile: true);
                return new SignInStart.Failed();
            }

            pending[id] = entry;
            entry.Expiry = ExpireLater(id, entry);
            return new SignInStart.Begun(id, address);
        }
        catch (Exception failure) when (failure is OperationCanceledException or OutputTooLargeException or IOException)
        {
            logger.LogWarning(failure, "A sign-in did not print its address");
            await End(id, entry, removeProfile: true);
            return new SignInStart.Failed();
        }
    }

    /// <summary>
    /// True for a code shaped like the provider's: one line, no spaces, two parts joined by a #. The tool asks again for
    /// a code of any other shape instead of ending, so such a code is refused here and never written to it.
    /// </summary>
    public static bool LooksWhole([NotNullWhen(true)] string? code) =>
        code is { Length: > 2 and <= LongestCode }
        && !code.Any(character => char.IsControl(character) || char.IsWhiteSpace(character))
        && code.Split('#') is [{ Length: > 0 }, { Length: > 0 }];

    /// <summary>Gives a waiting sign-in the code the person pasted, once, and says whether the tool accepted it.</summary>
    public async Task<SignInFinish> Finish(string id, string code, CancellationToken cancellation)
    {
        if (!Profiles.IsValidId(id) || !pending.TryRemove(id, out var entry))
        {
            return SignInFinish.Unknown;
        }

        await entry.Cancel.CancelAsync();
        var accepted = false;

        try
        {
            await entry.Process.Input.WriteAsync($"{code.Trim()}\n".AsMemory(), cancellation);
            await entry.Process.Input.FlushAsync(cancellation);
            entry.Process.Input.Close();

            using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
            limit.CancelAfter(options.Value.CommandTimeout);
            await DrainOutput(entry.Process, limit.Token);
            accepted = await entry.Process.WaitForExit(limit.Token) == 0;
        }
        catch (Exception failure) when (failure is OperationCanceledException or IOException or OutputTooLargeException)
        {
            logger.LogWarning(failure, "A pasted code was not answered in time");
        }

        await End(id, entry, removeProfile: !accepted);
        return accepted ? SignInFinish.SignedIn : SignInFinish.Refused;
    }

    /// <summary>Ends a waiting sign-in for this profile, if there is one, without removing the profile.</summary>
    public async Task Abandon(string id)
    {
        if (pending.TryRemove(id, out var entry))
        {
            await entry.Cancel.CancelAsync();
            await End(id, entry, removeProfile: false);
        }
    }

    #endregion

    #region Private Methods

    /// <summary>Reads the tool's first lines until the https address it asks the person to open.</summary>
    private async Task<Uri?> ReadAddress(ClaudeProcess process, CancellationToken cancellation)
    {
        var lines = new BoundedLines(process.Output, 16 * 1024, 64 * 1024);

        while (await lines.Next(cancellation) is { } line)
        {
            var text = line.Trim();

            if (text.StartsWith("https://", StringComparison.Ordinal)
                && Uri.TryCreate(text, UriKind.Absolute, out var address)
                && address.Scheme == Uri.UriSchemeHttps)
            {
                return address;
            }
        }

        return null;
    }

    /// <summary>Reads and drops what the tool prints after the code, so it never blocks on a full pipe.</summary>
    private static async Task DrainOutput(ClaudeProcess process, CancellationToken cancellation)
    {
        var lines = new BoundedLines(process.Output, 64 * 1024, 256 * 1024);

        while (await lines.Next(cancellation) is not null)
        {
        }
    }

    private async Task ExpireLater(string id, Pending entry)
    {
        await Task.Delay(options.Value.SignInTimeout, entry.Cancel.Token).ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);

        if (!entry.Cancel.IsCancellationRequested && pending.TryRemove(new KeyValuePair<string, Pending>(id, entry)))
        {
            logger.LogInformation("A sign-in was not finished in time and was ended");
            await End(id, entry, removeProfile: true);
        }
    }

    /// <summary>Stops the tool, removes its folder and, when asked, the profile, and gives the sign-in's place back.</summary>
    private async Task End(string id, Pending entry, bool removeProfile)
    {
        try
        {
            await entry.Process.DisposeAsync();
            entry.Work.Dispose();

            if (removeProfile)
            {
                profiles.Delete(id);
            }
        }
        finally
        {
            Interlocked.Decrement(ref taken);
        }
    }

    #endregion

    #region Nested Types

    private sealed class Pending(ClaudeProcess process, WorkFolder work)
    {
        #region Properties

        public ClaudeProcess Process { get; } = process;

        public WorkFolder Work { get; } = work;

        public CancellationTokenSource Cancel { get; } = new();

        public Task? Expiry { get; set; }

        #endregion
    }

    #endregion
}


/// <summary>How starting a sign-in went.</summary>
public abstract record SignInStart
{
    #region Nested Types

    public sealed record Begun(string Profile, Uri Address) : SignInStart;

    public sealed record Busy : SignInStart;

    /// <summary>The tool is being installed for the first sign-in.</summary>
    public sealed record Installing : SignInStart;

    /// <summary>The tool could not be installed lately.</summary>
    public sealed record InstallFailed : SignInStart;

    public sealed record Failed : SignInStart;

    #endregion
}


public enum SignInFinish
{
    SignedIn,
    Refused,
    Unknown,
}
