namespace Drover.Companion;

/// <summary>Moves queued bot calls between one locally approved SIM and the paired server.</summary>
internal static class CellularSession
{
    #region Private Fields

    private static CancellationTokenSource? current;

    private static readonly AndroidLog log = new();

    #endregion

    #region Constants

    private const string Controller = "com.forresttechnologies.drover.companion.cellular.CellularCalls";

    private const string Settings = "cellular-calling";

    private const string PriorConsentSession = "prior-consent-session";

    private const string AnnounceAsAiKey = "announce-as-ai";

    private const string LastRequest = "last-bot-request";

    #endregion

    #region Public Methods

    public static bool AskBeforeContinuing(Context context) =>
        Session(context) is not { } session
        || context.GetSharedPreferences(Settings, FileCreationMode.Private)?.GetString(PriorConsentSession, null) != session;

    public static void SetAskBeforeContinuing(Context context, bool ask)
    {
        var editor = context.GetSharedPreferences(Settings, FileCreationMode.Private)?.Edit();
        if (!ask && Session(context) is { } session)
        {
            editor?.PutString(PriorConsentSession, session);
        }
        else
        {
            editor?.Remove(PriorConsentSession);
        }

        editor?.Apply();
    }

    public static bool AnnounceAsAi(Context context) =>
        context.GetSharedPreferences(Settings, FileCreationMode.Private)?.GetBoolean(AnnounceAsAiKey, true) != false;

    public static void SetAnnounceAsAi(Context context, bool announce) =>
        context.GetSharedPreferences(Settings, FileCreationMode.Private)?.Edit()
            ?.PutBoolean(AnnounceAsAiKey, announce)
            ?.Apply();

    public static bool Enabled(Context context) => Session(context) is not null;

    public static bool Configured(Context context)
    {
        using var type = Java.Lang.Class.ForName(Controller, true, context.ClassLoader)!;
        using var method = type.GetMethod("isConfigured", Java.Lang.Class.FromType(typeof(Context)))!;
        using var configured = method.Invoke(null, context);
        return configured is Java.Lang.Boolean value && value.BooleanValue();
    }

    public static string? Session(Context context)
    {
        try
        {
            using var type = Java.Lang.Class.ForName(Controller, true, context.ClassLoader)!;
            using var method = type.GetMethod("session", Java.Lang.Class.FromType(typeof(Context)))!;
            using var session = method.Invoke(null, context);
            return session?.ToString();
        }
        catch (Exception unavailable) when (unavailable is Java.Lang.Exception or TypeLoadException)
        {
            log.LogWarning(unavailable, "Cellular readiness could not be read.");
            return null;
        }
    }

    public static void Setup(Activity activity)
    {
        using var type = Java.Lang.Class.ForName(Controller, true, activity.ClassLoader)!;
        using var method = type.GetMethod("enable", Java.Lang.Class.FromType(typeof(Activity)))!;
        method.Invoke(null, activity);
    }

    public static void Pause(Context context)
    {
        Stop();
        using var type = Java.Lang.Class.ForName(Controller, true, context.ClassLoader)!;
        using var method = type.GetMethod("disable", Java.Lang.Class.FromType(typeof(Context)))!;
        method.Invoke(null, context);
    }

    public static void Reset(Context context)
    {
        Stop();
        using var type = Java.Lang.Class.ForName(Controller, true, context.ClassLoader)!;
        using var method = type.GetMethod("reset", Java.Lang.Class.FromType(typeof(Context)))!;
        method.Invoke(null, context);
    }

    public static void Stop()
    {
        var session = Volatile.Read(ref current);
        if (session is not null)
        {
            lock (session)
            {
                if (current == session)
                {
                    session.Cancel();
                }
            }
        }
    }

    public static async Task Poll(
        Context context,
        ConnectorApi api,
        IConnectorTokenStore tokens,
        ILogger logger,
        CancellationToken stopping)
    {
        while (!stopping.IsCancellationRequested)
        {
            var session = Session(context);
            if (session is null)
            {
                await Task.Delay(TimeSpan.FromSeconds(5), stopping);
                continue;
            }

            var build = Build.Fingerprint;
            if (string.IsNullOrEmpty(build))
            {
                await Task.Delay(TimeSpan.FromSeconds(5), stopping);
                continue;
            }

            CellularOffer? offer;
            var started = TimeProvider.System.GetTimestamp();
            try
            {
                using var polling = CancellationTokenSource.CreateLinkedTokenSource(stopping);
                polling.CancelAfter(TimeSpan.FromSeconds(15));
                offer = await api.PollCellular(build, session, polling.Token,
                    AskBeforeContinuing(context), AnnounceAsAi(context));
            }
            catch (ConnectorRemovedException)
            {
                throw;
            }
            catch (OperationCanceledException) when (stopping.IsCancellationRequested)
            {
                throw;
            }
            catch (Exception problem) when (problem is HttpRequestException or ConnectorRefusedException
                or JsonException or TimeoutException or OperationCanceledException)
            {
                logger.LogWarning(problem, "The SIM call queue could not be checked. Trying again.");
                await Task.Delay(TimeSpan.FromSeconds(5), stopping);
                continue;
            }
            if (offer is null)
            {
                // Older servers answer immediately. Avoid a tight retry loop during rolling upgrades.
                if (TimeProvider.System.GetElapsedTime(started) < TimeSpan.FromSeconds(1))
                {
                    await Task.Delay(TimeSpan.FromSeconds(5), stopping);
                }
                continue;
            }

            if (!offer.FromBot || offer.RequestId == Guid.Empty || Seen(context, offer.RequestId))
            {
                await Task.Delay(TimeSpan.FromSeconds(5), stopping);
                continue;
            }

            try
            {
                Remember(context, offer.RequestId);
            }
            catch (IOException problem)
            {
                logger.LogWarning(problem, "The SIM call request could not be reserved safely.");
                await Task.Delay(TimeSpan.FromSeconds(5), stopping);
                continue;
            }

            try
            {
                await Run(context, api, tokens, offer, session, stopping);
            }
            catch (Exception problem) when (problem is ConnectorRefusedException or IOException or TimeoutException
                or JsonException or System.Net.WebSockets.WebSocketException
                or System.Net.Sockets.SocketException or ObjectDisposedException
                or Java.Lang.Exception or TypeLoadException)
            {
                logger.LogInformation(problem, "The SIM call ended before normal shutdown.");
            }
            catch (OperationCanceledException ended) when (!stopping.IsCancellationRequested)
            {
                logger.LogInformation(ended, "The SIM call authorization expired.");
            }
        }
    }

    #endregion

    #region Private Methods

    private static bool Seen(Context context, Guid requestId) =>
        context.GetSharedPreferences(Settings, FileCreationMode.Private)?.GetString(LastRequest, null)
            == requestId.ToString("N");

    private static void Remember(Context context, Guid requestId)
    {
        var saved = context.GetSharedPreferences(Settings, FileCreationMode.Private)?.Edit()
            ?.PutString(LastRequest, requestId.ToString("N"))
            ?.Commit();
        if (saved is not true)
        {
            throw new IOException("The phone could not remember this call request safely.");
        }
    }

    private static async Task Run(
        Context context,
        ConnectorApi api,
        IConnectorTokenStore tokens,
        CellularOffer offer,
        string deviceSession,
        CancellationToken stopping)
    {
        var now = DateTimeOffset.UtcNow;
        if (!offer.FromBot || offer.VerifiedBuild != Build.Fingerprint || offer.ExpiresAt <= now
            || offer.ExpiresAt > now.AddMinutes(10)
            || Session(context) != deviceSession
            || await tokens.Load(stopping) is not { } credential
            || offer.ConnectorId != credential.ConnectorId)
        {
            throw new ConnectorRefusedException("The SIM call did not match this paired phone.");
        }

        using var ending = CancellationTokenSource.CreateLinkedTokenSource(stopping);
        ending.CancelAfter(offer.ExpiresAt - now);
        if (Interlocked.CompareExchange(ref current, ending, null) is not null)
        {
            throw new ConnectorRefusedException("This phone is already handling a SIM call.");
        }

        try
        {
            var pair = ParcelFileDescriptor.CreateSocketPair()!;
            using var local = pair[0];
            using var remote = pair[1];
            using var handle = new System.Net.Sockets.SafeSocketHandle((IntPtr)local.DetachFd(), ownsHandle: true);
            using var socket = new System.Net.Sockets.Socket(handle);
            using var pipe = new System.Net.Sockets.NetworkStream(socket);
            using var type = Java.Lang.Class.ForName(Controller, true, context.ClassLoader)!;
            using var method = type.GetMethod("confirm", Java.Lang.Class.FromType(typeof(Context)),
                Java.Lang.Class.FromType(typeof(Java.Lang.String)), Java.Lang.Class.FromType(typeof(ParcelFileDescriptor)))!;
            using var json = new Java.Lang.String(JsonSerializer.Serialize(offer, JsonSerializerOptions.Web));
            method.Invoke(null, context, json, remote);
            using var connecting = CancellationTokenSource.CreateLinkedTokenSource(ending.Token);
            connecting.CancelAfter(TimeSpan.FromMinutes(1));
            var accepted = new byte[1];
            await pipe.ReadExactlyAsync(accepted, connecting.Token);
            if (accepted[0] == 1 && Session(context) == deviceSession
                && await tokens.Load(ending.Token) is { } paired
                && paired.ConnectorId == credential.ConnectorId && paired.Origin == credential.Origin)
            {
                await api.RunCellular(offer, pipe, ending.Token, AskBeforeContinuing(context),
                    AnnounceAsAi(context));
            }
        }
        finally
        {
            lock (ending)
            {
                Interlocked.CompareExchange(ref current, null, ending);
            }
        }
    }

    #endregion
}
