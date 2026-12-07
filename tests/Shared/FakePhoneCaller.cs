namespace Drover.Tests.Common;

/// <summary>A provider for engine tests that records outbound calls without making a network request.</summary>
public sealed class FakePhoneCallerProvider(
    string kind = "fake",
    string displayName = "Fake phone",
    PhoneCapabilities capabilities = PhoneCapabilities.Calls)
    : IPhoneCallerProvider
{
    #region Private Fields

    private readonly string apiKey = $"fake-phone-key-{Guid.NewGuid():N}";

    private readonly ConcurrentQueue<FakePhoneCall> calls = new();

    private readonly ConcurrentQueue<FakePhoneRead> reads = new();

    private int nextCall;

    #endregion

    #region Properties

    public string Kind => kind;

    public string DisplayName => displayName;

    public PhoneCapabilities Capabilities => capabilities;

    public string ApiKey => apiKey;

    public bool FailWithKey { get; set; }

    public IReadOnlyList<FakePhoneCall> Calls => [.. calls];

    public PhoneCallDetails? CallDetails { get; set; }

    public IReadOnlyList<FakePhoneRead> Reads => [.. reads];

    #endregion

    #region Interface Implementations

    public IPhoneCaller CreateClient(string apiKey) => new FakePhoneCaller(this, apiKey);

    public Task<ConnectionTestResult> TestConnection(string apiKey, CancellationToken cancellationToken) =>
        Task.FromResult(apiKey == this.apiKey
            ? ConnectionTestResult.Ok("The fake phone provider answered.")
            : ConnectionTestResult.Failed(ModelFailure.InvalidKey, "The provider rejected the key."));

    #endregion

    #region Internal Methods

    internal PlacedPhoneCall Place(PlacePhoneCallRequest request, string key, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();

        if (key != apiKey)
        {
            throw new PhoneCallerException(PhoneCallerFailure.InvalidKey, "The provider rejected the key.");
        }

        if (FailWithKey)
        {
            throw new PhoneCallerException(PhoneCallerFailure.ProviderError, $"The fake provider rejected {key}.");
        }

        PhoneNumberRules.EnsureCallable(request.PhoneNumber);
        var placed = new PlacedPhoneCall($"fake-call-{Interlocked.Increment(ref nextCall)}", PhoneCallStatus.Queued);
        calls.Enqueue(new(request, TenantScope.IsOpenInCurrentFlow, placed.CallId));
        return placed;
    }

    internal PhoneCallDetails Read(string callId, string key, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();

        if (key != apiKey)
        {
            throw new PhoneCallerException(PhoneCallerFailure.InvalidKey, "The provider rejected the key.");
        }

        reads.Enqueue(new(callId, TenantScope.IsOpenInCurrentFlow));
        return CallDetails
            ?? throw new PhoneCallerException(PhoneCallerFailure.NotFound, "The provider could not find that call.");
    }

    #endregion
}

public sealed class FakePhoneCaller(FakePhoneCallerProvider provider, string key) : IPhoneCaller
{
    #region Properties

    public string Kind => provider.Kind;

    #endregion

    #region Interface Implementations

    public Task<PlacedPhoneCall> PlaceCall(PlacePhoneCallRequest request, CancellationToken cancellationToken) =>
        Task.FromResult(provider.Place(request, key, cancellationToken));

    public Task<PhoneCallDetails> GetCall(string callId, CancellationToken cancellationToken) =>
        Task.FromResult(provider.Read(callId, key, cancellationToken));

    #endregion
}

public sealed record FakePhoneCall(PlacePhoneCallRequest Request, bool ScopeWasOpen, string Id);

public sealed record FakePhoneRead(string Id, bool ScopeWasOpen);
