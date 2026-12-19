namespace Drover.Contracts.Push;

/// <summary>
/// Input only: an Expo push token and the installation it belongs to. Never part of a response, and it prints
/// nothing of itself when logged.
/// </summary>
public sealed record ExpoPushDeviceRequest(string Token, Guid InstallationId)
{
    public override string ToString() => nameof(ExpoPushDeviceRequest);
}
