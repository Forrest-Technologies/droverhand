namespace Drover.Connector;

/// <summary>
/// The ACP session ids the connector remembers across a restart, one per agent, conversation and folder, so an agent
/// that can load a session picks its conversation up again. Ids only, never content. With no file it remembers
/// nothing past this process.
/// </summary>
internal sealed class AgentSessionBook(string? file, ILogger logger)
{
    #region Private Fields

    private readonly Lock gate = new();

    private Dictionary<string, string>? ids;

    #endregion

    #region Public Methods

    public string? Find((string Agent, string Conversation, string Folder) key)
    {
        lock (gate)
        {
            return Ids().GetValueOrDefault(Name(key));
        }
    }

    public void Remember((string Agent, string Conversation, string Folder) key, string id)
    {
        lock (gate)
        {
            Ids()[Name(key)] = id;
            Save();
        }
    }

    public void Forget((string Agent, string Conversation, string Folder) key)
    {
        lock (gate)
        {
            if (Ids().Remove(Name(key)))
            {
                Save();
            }
        }
    }

    #endregion

    #region Private Methods

    private static string Name((string Agent, string Conversation, string Folder) key) =>
        JsonSerializer.Serialize(new[] { key.Agent, key.Conversation, key.Folder });

    private Dictionary<string, string> Ids()
    {
        if (ids is not null)
        {
            return ids;
        }

        try
        {
            ids = file is not null && File.Exists(file)
                ? JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(file)) ?? []
                : [];
        }
        catch (Exception unreadable) when (unreadable is IOException or JsonException or UnauthorizedAccessException)
        {
            logger.LogWarning(unreadable, "The remembered agent sessions could not be read, so agents start new ones.");
            ids = [];
        }

        return ids;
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
            File.WriteAllText(file, JsonSerializer.Serialize(ids));
        }
        catch (Exception unwritable) when (unwritable is IOException or UnauthorizedAccessException)
        {
            logger.LogWarning(unwritable, "The agent sessions could not be remembered, so agents start new ones after a restart.");
        }
    }

    #endregion
}
