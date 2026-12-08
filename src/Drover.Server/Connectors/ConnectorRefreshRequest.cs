namespace Drover.Server.Connectors;

/// <summary>
/// The opaque refresh credential a paired connector presents to renew its bearer credential. Internal to the server so
/// no contract type in <c>Drover.Contracts</c> carries a token, and prints only its type name.
/// </summary>
internal sealed record ConnectorRefreshRequest(string RefreshToken)
{
    public override string ToString() => nameof(ConnectorRefreshRequest);
}
