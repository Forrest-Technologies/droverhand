namespace Drover.Domain.Connectors;

/// <summary>
/// The screen a person's computer reported: the primary display in pixels and the system it runs
/// (<c>windows</c>, <c>macos</c> or <c>linux</c>).
/// </summary>
public sealed record ConnectorScreen(int Width, int Height, string Platform);
