namespace Drover.Domain.Phone;

/// <summary>
/// A request to place an outbound call. <paramref name="PhoneNumber"/> is E.164; <see cref="PhoneNumberRules"/>
/// decides whether it may be dialed at all. <paramref name="Task"/> says what the call is for, in the person's own
/// terms, and is the instruction the provider gives the caller.
/// </summary>
public sealed record PlacePhoneCallRequest(
    string PhoneNumber,
    string Task,
    string? Voice = null,
    int? MaxDurationMinutes = null,
    string? FirstSentence = null);
