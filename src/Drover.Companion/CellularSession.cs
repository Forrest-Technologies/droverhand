namespace Drover.Companion;

/// <summary>One local, unnamed socket pair connects Android Telecom to the paired connector. No token crosses it.</summary>
internal static class CellularSession
{
    #region Private Fields

    private static CancellationTokenSource? current;

    #endregion

    #region Constants

    private const string Controller = "com.forresttechnologies.drover.companion.cellular.CellularCalls";

    #endregion

    #region Public Methods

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

    public static void Setup(Activity activity, bool enable)
    {
        using var type = Java.Lang.Class.ForName(Controller, true, activity.ClassLoader)!;
        using var method = type.GetMethod(enable ? "enable" : "disable", Java.Lang.Class.FromType(typeof(Activity)))!;
        method.Invoke(null, activity);
    }

    public static async Task Run(Activity activity, IConnectorTokenStore tokens, ILogger logger)
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromMinutes(10));
        if (Interlocked.CompareExchange(ref current, ending, null) is not null)
        {
            return;
        }

        try
        {
            var credential = await tokens.Load(ending.Token);
            if (credential is null || credential.Origin.Scheme != Uri.UriSchemeHttps)
            {
                Show(activity, "Pair this phone with an HTTPS server first.");
                return;
            }

            using var http = ConnectorHttp.Create(credential.Origin);
            // The screen loop owns persistent refreshes. Never write a stale pairing back during a call.
            var sessionTokens = new PendingTokenStore();
            await sessionTokens.Save(credential, ending.Token);
            using var api = new ConnectorApi(http, sessionTokens, TimeProvider.System);
            using var loading = CancellationTokenSource.CreateLinkedTokenSource(ending.Token);
            loading.CancelAfter(TimeSpan.FromSeconds(10));
            var offer = await api.GetCellularOffer(loading.Token);
            if (offer is null || offer.ConnectorId != credential.ConnectorId || offer.VerifiedBuild != Build.Fingerprint
                || offer.ExpiresAt <= DateTimeOffset.UtcNow || offer.ExpiresAt > DateTimeOffset.UtcNow.AddMinutes(10))
            {
                Show(activity, "No valid test call is authorized for this phone and Android build.");
                return;
            }

            if (activity.IsFinishing || activity.IsDestroyed || !activity.HasWindowFocus)
            {
                return;
            }

            var pair = ParcelFileDescriptor.CreateSocketPair()!;
            using var local = pair[0];
            using var remote = pair[1];
            using var handle = new System.Net.Sockets.SafeSocketHandle((IntPtr)local.DetachFd(), ownsHandle: true);
            using var socket = new System.Net.Sockets.Socket(handle);
            using var pipe = new System.Net.Sockets.NetworkStream(socket);
            using var type = Java.Lang.Class.ForName(Controller, true, activity.ClassLoader)!;
            using var method = type.GetMethod("confirm", Java.Lang.Class.FromType(typeof(Activity)),
                Java.Lang.Class.FromType(typeof(Java.Lang.String)), Java.Lang.Class.FromType(typeof(ParcelFileDescriptor)))!;
            using var json = new Java.Lang.String(JsonSerializer.Serialize(offer, JsonSerializerOptions.Web));
            method.Invoke(null, activity, json, remote);
            using var approval = CancellationTokenSource.CreateLinkedTokenSource(ending.Token);
            approval.CancelAfter(TimeSpan.FromMinutes(1));
            var accepted = new byte[1];
            await pipe.ReadExactlyAsync(accepted, approval.Token);
            if (accepted[0] == 1 && await tokens.Load(ending.Token) is { } paired
                && paired.ConnectorId == credential.ConnectorId && paired.Origin == credential.Origin)
            {
                await api.RunCellular(offer, pipe, ending.Token);
            }
        }
        catch (Exception problem) when (problem is not OutOfMemoryException)
        {
            logger.LogInformation(problem, "The cellular session ended.");
            Show(activity, "Cellular session ended. Check the phone app for any call still connected.");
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

    #region Private Methods

    private static void Show(Activity activity, string message)
    {
        if (!activity.IsDestroyed && !activity.IsFinishing)
        {
            Toast.MakeText(activity, message, ToastLength.Long)?.Show();
        }
    }

    #endregion
}
