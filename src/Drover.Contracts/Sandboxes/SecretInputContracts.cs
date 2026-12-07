namespace Drover.Contracts.Sandboxes;

public sealed record SecretInputCardRequest(Guid ToolCallId);

/// <summary>A secret the run's principal asks the server to type once, on the sandbox named by its call.</summary>
public sealed record SecretInputRequest(Guid ToolCallId, string Value, int X, int Y)
{
    #region Public Methods

    public override string ToString() => $"Secret input for tool call {ToolCallId}";

    #endregion
}

/// <summary>The server-owned context the person sees before a secret is sent.</summary>
public sealed record SecretInputCard(
    Guid ToolCallId,
    string Label,
    string WindowTitle,
    string? Origin,
    int X,
    int Y,
    bool Submit,
    int Width,
    int Height,
    byte[] Screenshot);
