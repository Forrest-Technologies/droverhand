namespace Drover.Connector.Cli;

/// <summary>The command line was not one the program understands; the message says why.</summary>
public sealed class CliUsageException(string message) : Exception(message);
