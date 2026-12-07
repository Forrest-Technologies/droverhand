namespace Drover.Domain.Phone;

/// <summary>
/// What the provider knows about a call it placed: its state, how long it lasted, who answered, its summary, and the
/// turns of the conversation. <paramref name="Completed"/> is the provider's own answer to "is the call over and its
/// record final", which is not the same question as <paramref name="Status"/> being
/// <see cref="PhoneCallStatus.Completed"/>.
/// </summary>
public sealed record PhoneCallDetails(
    string CallId,
    PhoneCallStatus Status,
    bool Completed,
    int? DurationSeconds,
    string? AnsweredBy,
    string? Summary,
    IReadOnlyList<PhoneCallTurn> Transcript);
