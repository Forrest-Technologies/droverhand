namespace Drover.Domain.Connectors;

/// <summary>One folder a person offered on their computer: its short display name and resolved path.</summary>
public sealed record ConnectorFolder(string Name, string Path);
