namespace Drover.Contracts.Voice;

/// <summary>
/// Whether a live call in this conversation can show a face. The answer names no provider, face, or key.
/// </summary>
public sealed record CallCapabilitiesResponse(bool VideoAvailable);
