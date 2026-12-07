namespace Drover.Adapters.Tests.Phone;

/// <summary>
/// A deterministic in-memory phone provider. No network, no clock: it accepts one key it made up at construction,
/// answers with a canned completed call, and counts the calls placed through it so tests can prove a refusal
/// placed none.
/// </summary>
public sealed class FakePhoneCallerProvider : IPhoneCallerProvider
{
    #region Private Fields

    private readonly string validKey = $"fake-phone-key-{Guid.NewGuid():N}";
    private int callsPlaced;

    #endregion

    #region Properties

    public string Kind => "fake";

    public string DisplayName => "Fake phone";

    public PhoneCapabilities Capabilities => PhoneCapabilities.Calls;

    /// <summary>The key this provider accepts. Built at run time; never a real credential.</summary>
    public string ValidKey => validKey;

    /// <summary>How many calls reached this provider, after every check passed.</summary>
    public int CallsPlaced => callsPlaced;

    #endregion

    #region Public Methods

    public IPhoneCaller CreateClient(string apiKey) => new FakePhoneCaller(this, apiKey);

    public Task<ConnectionTestResult> TestConnection(string apiKey, CancellationToken cancellationToken) =>
        Task.FromResult(apiKey == validKey
            ? ConnectionTestResult.Ok("The fake provider answered.")
            : ConnectionTestResult.Failed(ModelFailure.InvalidKey, "The provider rejected the key."));

    internal bool HasKey(string apiKey) => apiKey == validKey;

    internal void CallPlaced() => Interlocked.Increment(ref callsPlaced);

    #endregion
}

/// <summary>
/// The caller <see cref="FakePhoneCallerProvider"/> hands out. Refuses bad keys and bad numbers before counting
/// a call.
/// </summary>
public sealed class FakePhoneCaller(FakePhoneCallerProvider provider, string apiKey) : IPhoneCaller
{
    #region Private Fields

    private readonly ConcurrentDictionary<string, PhoneCallDetails> calls = new(StringComparer.Ordinal);
    private int nextCall;

    #endregion

    #region Properties

    public string Kind => provider.Kind;

    #endregion

    #region Public Methods

    public Task<PlacedPhoneCall> PlaceCall(PlacePhoneCallRequest request, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        EnsureKey();
        PhoneNumberRules.EnsureCallable(request.PhoneNumber);

        var id = $"call-{Interlocked.Increment(ref nextCall)}";
        var start = new DateTimeOffset(2026, 3, 2, 10, 0, 0, TimeSpan.Zero);
        var details = new PhoneCallDetails(
            id,
            PhoneCallStatus.Completed,
            Completed: true,
            DurationSeconds: 74,
            AnsweredBy: "person",
            Summary: "The person confirmed the appointment for Tuesday at ten.",
            Transcript:
            [
                new PhoneCallTurn("agent", "Hello, I am calling to confirm the appointment for Tuesday at ten.", start),
                new PhoneCallTurn("person", "Yes, Tuesday at ten works for me.", start.AddSeconds(42)),
            ]);
        calls[id] = details;
        provider.CallPlaced();
        return Task.FromResult(new PlacedPhoneCall(id, details.Status));
    }

    public Task<PhoneCallDetails> GetCall(string callId, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        EnsureKey();

        return calls.TryGetValue(callId, out var details)
            ? Task.FromResult(details)
            : throw new PhoneCallerException(PhoneCallerFailure.NotFound, "No call with that id exists.");
    }

    #endregion

    #region Private Methods

    private void EnsureKey()
    {
        if (!provider.HasKey(apiKey))
        {
            throw new PhoneCallerException(PhoneCallerFailure.InvalidKey, "The provider rejected the key.");
        }
    }

    #endregion
}
