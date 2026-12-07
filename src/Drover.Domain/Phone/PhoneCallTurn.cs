namespace Drover.Domain.Phone;

/// <summary>
/// One turn of a recorded call. Speaker names are the provider's own words (for example which side of the
/// conversation spoke); Drover does not interpret them.
/// </summary>
public sealed record PhoneCallTurn(string Speaker, string Text, DateTimeOffset? SpokenAt = null);
