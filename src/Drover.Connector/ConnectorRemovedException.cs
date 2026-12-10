namespace Drover.Connector;

/// <summary>The server no longer knows this computer: it was removed, or its person left the space.</summary>
public sealed class ConnectorRemovedException() : Exception(Sentence)
{
    #region Constants

    public const string Sentence = "This computer was removed in Drover.";

    #endregion
}
