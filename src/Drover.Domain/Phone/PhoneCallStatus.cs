namespace Drover.Domain.Phone;

/// <summary>Where a call is in its life, as the provider reports it.</summary>
public enum PhoneCallStatus
{
    /// <summary>The provider accepted the call and has not connected it yet.</summary>
    Queued,

    /// <summary>The call is connected and the conversation is under way.</summary>
    InProgress,

    /// <summary>The call ended and the provider has its record.</summary>
    Completed,

    /// <summary>The call could not be completed.</summary>
    Failed,

    /// <summary>The other end did not answer.</summary>
    NoAnswer,

    /// <summary>The call was ended before it connected or during the conversation.</summary>
    Cancelled,

    /// <summary>The provider reported something this build does not know.</summary>
    Unknown,
}
