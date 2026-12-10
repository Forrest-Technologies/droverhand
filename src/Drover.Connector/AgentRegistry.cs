namespace Drover.Connector;

/// <summary>
/// The agent programs this connector knows how to start, from the copy of the ACP agent registry bundled with it
/// (<c>AgentRegistry.json</c>, rebuilt by <c>scripts/update-agent-registry.py</c>). An agent is offered only when its
/// program is already on this computer's <c>PATH</c>: the connector downloads nothing and never asks the network.
/// </summary>
public static class AgentRegistry
{
    #region Private Fields

    private static readonly Lazy<IReadOnlyList<RegistryAgent>> bundled = new(Read);

    #endregion

    #region Properties

    /// <summary>Every agent in the bundled copy.</summary>
    public static IReadOnlyList<RegistryAgent> Bundled => bundled.Value;

    #endregion

    #region Public Methods

    /// <summary>
    /// The bundled agents whose program is in one of the folders of <paramref name="path"/> (this process's
    /// <c>PATH</c> when null), each with the program's full path, reported under its registry id.
    /// </summary>
    public static IReadOnlyList<AgentCommand> Installed(string? path = null)
    {
        var folders = (path ?? Environment.GetEnvironmentVariable("PATH") ?? string.Empty)
            .Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        List<AgentCommand> found = [];

        foreach (var agent in Bundled)
        {
            if (Find(agent.Command, folders) is { } program)
            {
                found.Add(new AgentCommand(agent.Id, program, agent.Arguments));
            }
        }

        return found;
    }

    /// <summary>
    /// The agents a connector offers: the ones the person named, then each installed one whose name the person did
    /// not use. A named agent always wins.
    /// </summary>
    public static IReadOnlyList<AgentCommand> WithInstalled(IReadOnlyList<AgentCommand> named, string? path = null) =>
        [.. named, .. Installed(path).Where(found => !named.Any(agent => string.Equals(agent.Name, found.Name, StringComparison.OrdinalIgnoreCase)))];

    #endregion

    #region Private Methods

    private static string? Find(string command, IEnumerable<string> folders)
    {
        string[] endings = OperatingSystem.IsWindows() ? [".exe", ".cmd"] : [string.Empty];

        return folders
            .SelectMany(folder => endings.Select(ending => Path.Combine(folder, $"{command}{ending}")))
            .FirstOrDefault(File.Exists);
    }

    private static IReadOnlyList<RegistryAgent> Read()
    {
        using var stream = typeof(AgentRegistry).Assembly.GetManifestResourceStream("Drover.Connector.AgentRegistry.json")
            ?? throw new InvalidOperationException("The bundled agent registry is missing from this build.");

        return JsonSerializer.Deserialize<RegistryFile>(stream, JsonSerializerOptions.Web)?.Agents ?? [];
    }

    #endregion

    #region Nested Types

    private sealed record RegistryFile(string RegistryVersion, IReadOnlyList<RegistryAgent> Agents);

    #endregion
}

/// <summary>One agent of the bundled registry: its id and name there, and the program and arguments that start it.</summary>
public sealed record RegistryAgent(string Id, string Name, string Command, IReadOnlyList<string> Arguments);
