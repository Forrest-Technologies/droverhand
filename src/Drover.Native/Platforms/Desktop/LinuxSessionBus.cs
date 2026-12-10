namespace Drover.Native.Platform;

/// <summary>
/// What the screen's checks ask a Linux session through its message bus: whether the accessibility service (AT-SPI)
/// runs and apps are told to answer it, and how to turn it on. Each question opens a connection of its own and lets
/// it go, so a session bus that went away is found out at the next question and nothing is held between them
/// (docs/architecture/22-your-own-computer.md, "Asked when needed").
/// </summary>
internal static class LinuxSessionBus
{
    #region Constants

    /// <summary>The longest one question may take. A bus that does not answer is a service that is not running.</summary>
    public static readonly TimeSpan Limit = TimeSpan.FromSeconds(2);

    private const string Bus = "org.freedesktop.DBus";

    private const string BusPath = "/org/freedesktop/DBus";

    private const string Properties = "org.freedesktop.DBus.Properties";

    private const string AccessibilityBus = "org.a11y.Bus";

    private const string AccessibilityPath = "/org/a11y/bus";

    private const string AccessibilityStatus = "org.a11y.Status";

    private const string Login = "org.freedesktop.login1";

    // The session the caller is in, as the login service resolves it.
    private const string LoginSession = "/org/freedesktop/login1/session/auto";

    #endregion

    #region Public Methods

    /// <summary>The probes the checks use on this computer.</summary>
    public static ScreenProbes Probes(ILogger logger) => new(
        cancellationToken => Accessibility(logger, cancellationToken),
        cancellationToken => TurnOnAccessibility(logger, cancellationToken));

    /// <summary>
    /// Running when the service has a name on the bus and says apps are to answer it. Not running when it could be
    /// started, or runs and is switched off. Not installed when the bus knows no such service, or there is no bus.
    /// </summary>
    public static async Task<LinuxAccessibility> Accessibility(ILogger logger, CancellationToken cancellationToken)
    {
        try
        {
            using var connection = await Connect(cancellationToken);

            if (await connection.CallMethodAsync(NameHasOwner(connection), static (message, _) => message.GetBodyReader().ReadBool(), connection)
                .WaitAsync(Limit, cancellationToken))
            {
                var enabled = await connection.CallMethodAsync(
                        IsEnabled(connection),
                        static (message, _) => message.GetBodyReader().ReadVariantValue().GetBool(),
                        connection)
                    .WaitAsync(Limit, cancellationToken);
                return enabled ? LinuxAccessibility.Running : LinuxAccessibility.NotRunning;
            }

            var startable = await connection.CallMethodAsync(
                    Activatable(connection),
                    static (message, _) => message.GetBodyReader().ReadArrayOfString(),
                    connection)
                .WaitAsync(Limit, cancellationToken);
            return startable.Contains(AccessibilityBus, StringComparer.Ordinal) ? LinuxAccessibility.NotRunning : LinuxAccessibility.NotInstalled;
        }
        catch (Exception exception) when (exception is IOException or DBusErrorReplyException or TimeoutException or InvalidOperationException or SocketException)
        {
            logger.LogInformation("The session bus did not say whether the accessibility service runs ({Kind}).", exception.GetType().Name);
            return LinuxAccessibility.NotInstalled;
        }
    }

    /// <summary>
    /// Starts the service, by asking it for its address, which the bus answers by starting it, and tells apps to
    /// answer it. The line is checked again afterwards, so a service that did not start still says so.
    /// </summary>
    public static async Task TurnOnAccessibility(ILogger logger, CancellationToken cancellationToken)
    {
        try
        {
            using var connection = await Connect(cancellationToken);
            await connection.CallMethodAsync(GetAddress(connection)).WaitAsync(Limit, cancellationToken);
            await connection.CallMethodAsync(Enable(connection)).WaitAsync(Limit, cancellationToken);
        }
        catch (Exception exception) when (exception is IOException or DBusErrorReplyException or TimeoutException or InvalidOperationException or SocketException)
        {
            logger.LogWarning("The accessibility service could not be turned on ({Kind}).", exception.GetType().Name);
        }
    }

    /// <summary>
    /// True when the login service says this session is locked (<c>LockedHint</c>), which the desktop's own lock
    /// screen sets. False when it says it is not, and when it cannot be asked: a computer without that service is not
    /// taken for locked, or no bot could ever use it.
    /// </summary>
    public static async Task<bool> Locked(ILogger logger, CancellationToken cancellationToken)
    {
        try
        {
            using var connection = await Connect(DBusAddress.System, cancellationToken);
            return await connection.CallMethodAsync(
                    LockedHint(connection),
                    static (message, _) => message.GetBodyReader().ReadVariantValue().GetBool(),
                    connection)
                .WaitAsync(Limit, cancellationToken);
        }
        catch (Exception exception) when (exception is IOException or DBusErrorReplyException or TimeoutException or InvalidOperationException or SocketException)
        {
            logger.LogDebug("The login service did not say whether this session is locked ({Kind}).", exception.GetType().Name);
            return false;
        }
    }

    #endregion

    #region Private Methods

    private static MessageBuffer LockedHint(DBusConnection connection)
    {
        using var writer = connection.GetMessageWriter();
        writer.WriteMethodCallHeader(Login, LoginSession, Properties, "Get", "ss");
        writer.WriteString("org.freedesktop.login1.Session");
        writer.WriteString("LockedHint");
        return writer.CreateMessage();
    }

    private static Task<DBusConnection> Connect(CancellationToken cancellationToken) => Connect(DBusAddress.Session, cancellationToken);

    private static async Task<DBusConnection> Connect(string? address, CancellationToken cancellationToken)
    {
        if (string.IsNullOrEmpty(address))
        {
            throw new IOException("The message bus is unavailable.");
        }

        var connection = new DBusConnection(address);

        try
        {
            await connection.ConnectAsync().AsTask().WaitAsync(Limit, cancellationToken);
            return connection;
        }
        catch
        {
            connection.Dispose();
            throw;
        }
    }

    // A writer cannot live across an await, so each request is built before its call.
    private static MessageBuffer NameHasOwner(DBusConnection connection)
    {
        using var writer = connection.GetMessageWriter();
        writer.WriteMethodCallHeader(Bus, BusPath, Bus, "NameHasOwner", "s");
        writer.WriteString(AccessibilityBus);
        return writer.CreateMessage();
    }

    private static MessageBuffer Activatable(DBusConnection connection)
    {
        using var writer = connection.GetMessageWriter();
        writer.WriteMethodCallHeader(Bus, BusPath, Bus, "ListActivatableNames", "");
        return writer.CreateMessage();
    }

    private static MessageBuffer IsEnabled(DBusConnection connection)
    {
        using var writer = connection.GetMessageWriter();
        writer.WriteMethodCallHeader(AccessibilityBus, AccessibilityPath, Properties, "Get", "ss");
        writer.WriteString(AccessibilityStatus);
        writer.WriteString("IsEnabled");
        return writer.CreateMessage();
    }

    private static MessageBuffer GetAddress(DBusConnection connection)
    {
        using var writer = connection.GetMessageWriter();
        writer.WriteMethodCallHeader(AccessibilityBus, AccessibilityPath, AccessibilityBus, "GetAddress", "");
        return writer.CreateMessage();
    }

    private static MessageBuffer Enable(DBusConnection connection)
    {
        using var writer = connection.GetMessageWriter();
        writer.WriteMethodCallHeader(AccessibilityBus, AccessibilityPath, Properties, "Set", "ssv");
        writer.WriteString(AccessibilityStatus);
        writer.WriteString("IsEnabled");
        writer.WriteVariantBool(true);
        return writer.CreateMessage();
    }

    #endregion
}
