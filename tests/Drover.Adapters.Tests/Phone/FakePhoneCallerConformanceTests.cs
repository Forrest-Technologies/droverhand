namespace Drover.Adapters.Tests.Phone;

/// <summary>
/// The adapter conformance suite run against the deterministic fake: no network, no clock, no randomness. The same
/// suite runs every real adapter, so everything it demands is something a person can rely on from any of them.
/// </summary>
public sealed class FakePhoneCallerConformanceTests : PhoneCallerConformance
{
    #region Rig

    protected override PhoneCallerRig Rig(PhoneCallerScenario scenario)
    {
        var provider = new FakePhoneCallerProvider();
        var key = scenario == PhoneCallerScenario.ValidKey ? provider.ValidKey : $"wrong-key-{Guid.NewGuid():N}";
        var caller = provider.CreateClient(key);
        return new PhoneCallerRig(provider, caller, key, () => provider.CallsPlaced);
    }

    #endregion
}
