namespace Drover.Contracts.Phone;

/// <summary>
/// Input only: connects one phone provider to the space. The key never comes back in any response, and no response
/// says anything but whether one is stored.
/// </summary>
public sealed record SetPhoneConnectionRequest(string? Kind, string? ApiKey)
{
    public override string ToString() => nameof(SetPhoneConnectionRequest);
}

/// <summary>Input only: the new key for one phone connection of the space. Never part of a response.</summary>
public sealed record ReplacePhoneKeyRequest(string? ApiKey)
{
    public override string ToString() => nameof(ReplacePhoneKeyRequest);
}

/// <summary>
/// A kind of phone provider this server offers, its key hint (never a key), what capabilities it declares, and the
/// plain-language tools a ready connection of this kind adds to the space.
/// </summary>
public sealed record PhoneConnectionKindResponse(
    string Kind,
    string DisplayName,
    string KeyHint,
    IReadOnlyList<string> Capabilities,
    IReadOnlyList<string> Tools);

/// <summary>
/// One phone provider connected to the space. <see cref="HasKey"/> says a key is stored; the key is never returned.
/// The status is "pending", "ready" or "failed"; <see cref="Tools"/> is populated only while the status is "ready".
/// </summary>
public sealed record PhoneConnectionResponse(
    string Kind,
    string DisplayName,
    bool HasKey,
    string Status,
    DateTimeOffset? TestedAt,
    string? LastError,
    IReadOnlyList<string> Capabilities,
    IReadOnlyList<string> Tools);

/// <summary>
/// What the phone setup screen needs: every connected provider in the space, every provider kind this server offers,
/// and whether this server allows phone calls at all (deployment rule AllowPhoneCalls).
/// </summary>
public sealed record PhoneConnectionViewResponse(
    IReadOnlyList<PhoneConnectionResponse> Connections,
    IReadOnlyList<PhoneConnectionKindResponse> Kinds,
    bool PhoneCallsAllowed);

/// <summary>What a test found: whether the provider answered, how it went, and the connection after it.</summary>
public sealed record PhoneConnectionTestResponse(bool Succeeded, string? Failure, string Message, PhoneConnectionResponse Connection);
