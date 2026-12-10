namespace Drover.Connector;

/// <summary>
/// The apps the person chose "Always allow" for, kept on this computer only and never sent anywhere: what the system
/// calls each app, and its name for the list the person removes from. With no file it remembers nothing past this
/// process. A file that cannot be read allows nothing, so each app asks again.
/// </summary>
public sealed class AllowedApps(string? file, ILogger logger)
{
    #region Private Fields

    private readonly Lock gate = new();

    private List<AllowedApp>? apps;

    #endregion

    #region Public Methods

    /// <summary>The apps bots may always use, for "Apps bots may always use" in the desktop app.</summary>
    public IReadOnlyList<AllowedApp> List()
    {
        lock (gate)
        {
            return [.. Apps()];
        }
    }

    /// <summary>The person's Remove: the app asks again at its next use, in every conversation.</summary>
    public bool Remove(string id)
    {
        lock (gate)
        {
            if (Apps().RemoveAll(app => string.Equals(app.Id, ScreenLimits.Identity(id), StringComparison.Ordinal)) == 0)
            {
                return false;
            }

            Save();
            return true;
        }
    }

    #endregion

    #region Kept By Screen Jobs

    internal bool Allows(string identity)
    {
        lock (gate)
        {
            return Apps().Any(app => string.Equals(app.Id, identity, StringComparison.Ordinal));
        }
    }

    internal void Add(string identity, string name)
    {
        lock (gate)
        {
            if (Apps().Any(app => string.Equals(app.Id, identity, StringComparison.Ordinal)))
            {
                return;
            }

            Apps().Add(new AllowedApp(identity, name));
            Save();
        }
    }

    #endregion

    #region The File

    private List<AllowedApp> Apps()
    {
        if (apps is not null)
        {
            return apps;
        }

        try
        {
            var read = file is not null && File.Exists(file)
                ? JsonSerializer.Deserialize<List<AllowedApp>>(File.ReadAllText(file)) ?? []
                : [];

            // An entry somebody wrote by hand counts only when it is an identity as this computer writes one.
            apps = [.. read.Where(app => app?.Id is not null && string.Equals(ScreenLimits.Identity(app.Id), app.Id, StringComparison.Ordinal))];
        }
        catch (Exception unreadable) when (unreadable is IOException or JsonException or UnauthorizedAccessException)
        {
            logger.LogWarning(unreadable, "The apps bots may always use could not be read, so each app asks again.");
            apps = [];
        }

        return apps;
    }

    private void Save()
    {
        if (file is null)
        {
            return;
        }

        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(file))!);
            File.WriteAllText(file, JsonSerializer.Serialize(apps));
        }
        catch (Exception unwritable) when (unwritable is IOException or UnauthorizedAccessException)
        {
            logger.LogWarning(unwritable, "The apps bots may always use could not be saved, so they ask again after a restart.");
        }
    }

    #endregion
}


/// <summary>An app the person always allows: what the system calls it, and its name as the person saw it.</summary>
public sealed record AllowedApp(
    [property: JsonPropertyName("id")] string Id,
    [property: JsonPropertyName("name")] string Name);


/// <summary>
/// What the desktop app asks the person the first time a bot acts in an app in a conversation: the app's name, what
/// the system calls it, the conversation, whose computer it is, and the name of the bot the person talks to there,
/// already made safe to show (<see cref="ScreenJobs.BotName"/>).
/// </summary>
public sealed record ScreenAppQuestion(string App, string AppId, string Conversation, ScreenCaller Caller, string Bot);


/// <summary>The person's answer. Anything but one of the two allows is a no.</summary>
public enum ScreenAppAnswer
{
    DontAllow,
    AllowOnce,
    AlwaysAllow,
}


/// <summary>
/// What the desktop app shows of the screen: a bot holds it, the person paused it, the app in use, and the name of
/// the bot the holding conversation's person talks to, made safe to show. The app and the bot are null outside a session.
/// </summary>
public sealed record ScreenStatus(bool Active, bool Paused, string? App, string? Bot = null);
