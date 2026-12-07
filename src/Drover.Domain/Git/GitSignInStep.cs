namespace Drover.Domain.Git;

/// <summary>
/// A device sign-in under way. <see cref="DeviceCode"/> stays on the server; the person sees the address and
/// <see cref="UserCode"/>.
/// </summary>
public sealed record GitSignInStep(Uri VerificationAddress, string UserCode, string DeviceCode, TimeSpan Interval, TimeSpan Lifetime);
