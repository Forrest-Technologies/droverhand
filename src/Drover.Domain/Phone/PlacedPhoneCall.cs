namespace Drover.Domain.Phone;

/// <summary>The provider's answer to a placed call: its id and where the call stands.</summary>
public sealed record PlacedPhoneCall(string CallId, PhoneCallStatus Status);
