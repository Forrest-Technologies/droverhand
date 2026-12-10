namespace Drover.Connector.Cli;

/// <summary>
/// What the program keeps between starts beside its credential: the server, the offered folders, and the agent
/// commands the person named.
/// </summary>
public sealed record CliSettings(string Origin, IReadOnlyList<string> Folders, IReadOnlyList<string>? Agents = null)
{
    #region Public Methods

    public static async Task<CliSettings?> Load(string path, CancellationToken cancellationToken)
    {
        if (!File.Exists(path))
        {
            return null;
        }

        await using var stream = File.OpenRead(path);
        return await JsonSerializer.DeserializeAsync<CliSettings>(stream, JsonSerializerOptions.Web, cancellationToken);
    }

    public async Task Save(string path, CancellationToken cancellationToken)
    {
        await using var stream = File.Create(path);
        await JsonSerializer.SerializeAsync(stream, this, JsonSerializerOptions.Web, cancellationToken);
    }

    #endregion
}
