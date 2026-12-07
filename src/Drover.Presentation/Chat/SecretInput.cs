namespace Drover.Ui.Chat;

public enum SecretInputPhase
{
    Asked,
    Typed,
    NotTyped,
}

/// <summary>
/// A secret request as the conversation shows it. The value is never part of this model or any persisted state.
/// </summary>
public sealed record SecretInput(
    Guid ToolCallId,
    string Label,
    int X,
    int Y,
    bool Submit,
    SecretInputPhase Phase);
