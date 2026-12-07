namespace Drover.Domain.Phone;

/// <summary>
/// Places and reads outbound phone calls through one phone provider. Implementations live in
/// <c>Drover.Adapters.*</c>; this contract carries no vendor types. The number is checked by
/// <see cref="PhoneNumberRules"/> before any provider is asked, so an emergency or premium-rate number never
/// reaches one.
/// </summary>
public interface IPhoneCaller
{
    /// <summary>The provider kind this client talks to, for example a provider's short name.</summary>
    string Kind { get; }

    /// <summary>
    /// Places an outbound call for <paramref name="request"/>. Throws <see cref="PhoneCallerException"/> with
    /// <see cref="PhoneCallerFailure.Refused"/> for an emergency or premium-rate number and
    /// <see cref="PhoneCallerFailure.InvalidNumber"/> for one that is not E.164; in both cases no call is placed.
    /// Cancellation throws <see cref="OperationCanceledException"/>.
    /// </summary>
    Task<PlacedPhoneCall> PlaceCall(PlacePhoneCallRequest request, CancellationToken cancellationToken);

    /// <summary>
    /// Reads a call placed earlier. Throws <see cref="PhoneCallerException"/> with
    /// <see cref="PhoneCallerFailure.NotFound"/> when no call with <paramref name="callId"/> exists. Cancellation
    /// throws <see cref="OperationCanceledException"/>.
    /// </summary>
    Task<PhoneCallDetails> GetCall(string callId, CancellationToken cancellationToken);
}
