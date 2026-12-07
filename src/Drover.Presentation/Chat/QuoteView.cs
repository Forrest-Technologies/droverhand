namespace Drover.Ui.Chat;

/// <summary>
/// A card answer's question, or a message being replied to. A null <see cref="Text"/> uses the bot's question.
/// </summary>
public sealed record QuoteView(
    string? Author,
    string? Text,
    Guid? CardCallId,
    string? MessageKey,
    bool Reachable,
    string? Note = null);
