namespace Drover.Connector;

/// <summary>A job or a start the connector refuses, with the sentence the person or the bot is shown.</summary>
public sealed class ConnectorRefusedException(string message) : Exception(message);
